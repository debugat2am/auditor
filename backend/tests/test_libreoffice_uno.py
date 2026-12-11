"""Office-free tests for app.services.libreoffice_uno and LibreOfficeBridge's UNO/fallback wiring.

The real UNO script needs LibreOffice + python3-uno (covered by the LibreOffice export tests in Docker). Here the
script body is replaced by small Python stand-ins so the process-group lifecycle (timeout kill, post-run sweep,
error propagation) and the bridge's fallback/health reporting are verified on any host, Windows included.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

import app.services.libreoffice_uno as lu
import app.services.office_bridge as ob
from app.services.office_bridge import LibreOfficeBridge

# Stand-in "UNO script": starts a long-sleeping grandchild (as soffice would be), records its PID, then
# either hangs or exits. argv[1] = pid file, argv[2] = "hang" | "exit"; the caller appends the deadline.
# Like the real script's soffice, the grandchild gets DEVNULL stdio so it never holds the caller's pipes open.
_STAND_IN = textwrap.dedent(
    """
    import subprocess, sys, time
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with open(sys.argv[1], "w") as fh:
        fh.write(str(child.pid))
    if sys.argv[2] == "hang":
        time.sleep(120)
    """
)


def _alive(pid: int) -> bool:
    if os.name == "posix":
        stat = Path(f"/proc/{pid}/stat")
        if stat.exists():  # Linux: a zombie (state Z) is dead, merely not yet reaped
            try:
                return stat.read_text().split()[2] != "Z"
            except OSError:
                return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
    return str(pid) in out


def _wait_dead(pid: int, secs: float = 10.0) -> bool:
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if not _alive(pid):
            return True
        time.sleep(0.1)
    return False


def _read_pid(pid_file: Path, secs: float = 10.0) -> int:
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if pid_file.exists() and pid_file.read_text().strip():
            return int(pid_file.read_text())
        time.sleep(0.05)
    raise AssertionError("stand-in script never recorded its child PID")


def test_uno_script_compiles_and_watchdog_deadline_is_below_caller_timeout() -> None:
    compile(lu.UNO_DOCX_TO_PDF_SCRIPT, "<uno_script>", "exec")
    assert 0 < lu.UNO_SCRIPT_DEADLINE_S < lu.UNO_EXPORT_TIMEOUT_S
    # The in-script group kill must only ever target a group the script leads (never the caller's group).
    assert "os.getpgid(0) == os.getpid()" in lu.UNO_DOCX_TO_PDF_SCRIPT


def test_timeout_kills_the_whole_process_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lu, "UNO_DOCX_TO_PDF_SCRIPT", _STAND_IN)
    monkeypatch.setattr(lu, "UNO_EXPORT_TIMEOUT_S", 4.0)
    pid_file = tmp_path / "child.pid"
    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match="timed out"):
        lu.run_uno_export_script(sys.executable, [str(pid_file), "hang"])
    assert time.monotonic() - t0 < 30
    child = _read_pid(pid_file)
    assert _wait_dead(child), f"grandchild {child} (stand-in for soffice) survived the timeout kill"


def test_nonzero_exit_raises_with_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lu, "UNO_DOCX_TO_PDF_SCRIPT", "import sys; sys.stderr.write('boom-uno'); sys.exit(3)")
    with pytest.raises(subprocess.CalledProcessError) as info:
        lu.run_uno_export_script(sys.executable, [])
    assert info.value.returncode == 3 and "boom-uno" in info.value.stderr


@pytest.mark.skipif(os.name != "posix", reason="post-run group sweep is guaranteed on POSIX only (documented)")
def test_post_run_sweep_reaps_leftover_child_after_normal_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lu, "UNO_DOCX_TO_PDF_SCRIPT", _STAND_IN)
    pid_file = tmp_path / "child.pid"
    lu.run_uno_export_script(sys.executable, [str(pid_file), "exit"])  # script exits 0, child left running
    child = _read_pid(pid_file)
    assert _wait_dead(child), f"leftover child {child} was not swept after a normal exit"


# ---- LibreOfficeBridge wiring: UNO first, `--convert-to` fallback, honest reason, health flag ----

def _fake_soffice(monkeypatch: pytest.MonkeyPatch, calls: list[list[str]]) -> None:
    monkeypatch.setattr(LibreOfficeBridge, "_find_binary", staticmethod(lambda: "soffice-fake"))

    def fake_run(cmd, **_kw):  # stands in for `soffice --convert-to pdf --outdir <dir> <docx>`
        calls.append(list(cmd))
        out_dir, docx = Path(cmd[cmd.index("--outdir") + 1]), Path(cmd[-1])
        (out_dir / f"{docx.stem}.pdf").write_bytes(b"%PDF-fallback")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(ob.subprocess, "run", fake_run)


def test_bridge_uses_uno_when_it_succeeds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    _fake_soffice(monkeypatch, calls)
    monkeypatch.setattr(ob, "find_uno_python", lambda _binary: "uno-python")
    monkeypatch.setattr(ob, "run_uno_export_script", lambda _py, args: Path(args[2]).write_bytes(b"%PDF-uno"))
    docx = tmp_path / "note.docx"
    docx.write_bytes(b"docx")
    bridge = LibreOfficeBridge()
    out = bridge.convert_docx_to_pdf(docx, tmp_path / "note.pdf")
    assert out.read_bytes() == b"%PDF-uno"
    assert bridge.last_pdf_method == "uno_toc_refresh" and bridge.last_pdf_fallback_reason is None
    assert calls == []  # --convert-to never ran


@pytest.mark.parametrize(
    "uno_python, uno_error, reason_part",
    [
        (None, None, "No UNO-capable Python interpreter"),
        ("uno-python", RuntimeError("UNO export timed out after 120s; its process group was killed"), "timed out"),
        ("uno-python", subprocess.CalledProcessError(1, "py", stderr="could not connect"), "could not connect"),
    ],
)
def test_bridge_falls_back_to_convert_to_and_records_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, uno_python, uno_error, reason_part
) -> None:
    calls: list[list[str]] = []
    _fake_soffice(monkeypatch, calls)
    monkeypatch.setattr(ob, "find_uno_python", lambda _binary: uno_python)

    def failing_uno(_py, _args):
        raise uno_error

    monkeypatch.setattr(ob, "run_uno_export_script", failing_uno)
    docx = tmp_path / "note.docx"
    docx.write_bytes(b"docx")
    bridge = LibreOfficeBridge()
    out = bridge.convert_docx_to_pdf(docx, tmp_path / "out" / "note.pdf")
    assert out.read_bytes() == b"%PDF-fallback"
    assert bridge.last_pdf_method == "convert_to_fallback"
    assert reason_part in (bridge.last_pdf_fallback_reason or "")
    assert len(calls) == 1 and "--convert-to" in calls[0]


def test_describe_reports_uno_toc_refresh_availability(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(LibreOfficeBridge, "_find_binary", staticmethod(lambda: "soffice-fake"))
    monkeypatch.setattr(ob, "find_uno_python", lambda _binary: "uno-python")
    assert LibreOfficeBridge().describe()["uno_toc_refresh_available"] is True
    monkeypatch.setattr(ob, "find_uno_python", lambda _binary: None)
    info = LibreOfficeBridge().describe()
    assert info == {"backend": "libreoffice", "available": True, "binary": "soffice-fake",
                    "uno_toc_refresh_available": False}
