"""Ruled tables of a PDF, page by page. Long files are shared between helper processes when the machine has room.

The helpers run the same code on the same file, so the result does not depend on their number. If a helper fails, the file is
read in this process as before. Run as a module it prints the tables of a page range: python -m app.services.table_reader FILE 1 40
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pdfplumber

LONG_FILE = 120  # pages; below this the start of a helper costs more than it saves
_TIMEOUT = 600   # seconds for one helper
Tables = dict[int, list[list[list[str]]]]


def spare_workers(gb_each: float, most: int = 3) -> int:
    """How many readers may work at the same time: two processor threads and `gb_each` of free memory for each. 1 means no sharing."""
    try:
        cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
        free = next(int(ln.split()[1]) / 1024**2 for ln in Path("/proc/meminfo").read_text().splitlines() if ln.startswith("MemAvailable"))
        limit, used = (Path("/sys/fs/cgroup") / n for n in ("memory.max", "memory.current"))
        if limit.is_file() and (cap := limit.read_text().strip()) != "max":  # a container can have less than its host
            free = min(free, (int(cap) - int(used.read_text())) / 1024**3)
        quota = Path("/sys/fs/cgroup/cpu.max")
        if quota.is_file() and (q := quota.read_text().split())[0] != "max":
            cpus = min(cpus, int(q[0]) // int(q[1]))
    except (OSError, ValueError, StopIteration, IndexError, ZeroDivisionError):
        return 1  # nothing is known about the machine
    return max(1, min(most, cpus // 2, int((free - 1) // gb_each)))


def read_tables(content: bytes, first: int = 1, last: int | None = None) -> Tables:
    out: Tables = {}
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        for number, page in enumerate(pdf.pages[first - 1:last], start=first):
            cleaned = []
            for table in page.extract_tables() or []:
                rows = [[("" if cell is None else str(cell).replace("\n", " ").strip()) for cell in row]
                        for row in table if any(cell is not None and str(cell).strip() for cell in row)]
                if rows:
                    cleaned.append(rows)
            out[number] = cleaned
            page.close()  # Release per-page layout caches on long prospectuses.
    return out


def tables_by_page(content: bytes, pages: int) -> Tables:
    workers = spare_workers(gb_each=0.7) if pages >= LONG_FILE else 1
    if workers > 1:
        try:
            return _shared(content, pages, workers)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass  # read it here instead
    return read_tables(content)


def _shared(content: bytes, pages: int, workers: int) -> Tables:
    size = -(-pages // workers)
    with tempfile.TemporaryDirectory(prefix="auditor-tables-") as folder:
        source = Path(folder) / "source.pdf"
        source.write_bytes(content)
        running, outputs = [], []
        try:
            for k in range(workers):
                target = Path(folder) / f"{k}.json"
                first, last = k * size + 1, min(pages, (k + 1) * size)
                if first > last:
                    break
                outputs.append(target)
                with target.open("wb") as sink:
                    running.append(subprocess.Popen([sys.executable, "-m", "app.services.table_reader", str(source), str(first), str(last)],
                                                    stdout=sink, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, cwd=Path(__file__).resolve().parents[2]))
            for helper in running:
                if helper.wait(timeout=_TIMEOUT):
                    raise subprocess.SubprocessError("a table helper failed")
        finally:
            for helper in running:
                if helper.poll() is None:
                    helper.kill()
                    helper.wait()
        out = {int(n): tables for target in outputs for n, tables in json.loads(target.read_text(encoding="utf-8")).items()}
    if sorted(out) != list(range(1, pages + 1)):
        raise ValueError("a page is missing")
    return out


if __name__ == "__main__":
    print(json.dumps(read_tables(Path(sys.argv[1]).read_bytes(), int(sys.argv[2]), int(sys.argv[3]))))
