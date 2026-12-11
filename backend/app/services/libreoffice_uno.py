"""LibreOffice UNO DOCX -> PDF export with Table of Contents / field refresh (used by LibreOfficeBridge).

`soffice --convert-to pdf` never rebuilds a TOC field, so the IC Note would show a stale placeholder. This module
runs a small script under a Python interpreter that can `import uno`, which drives a private headless soffice over
UNO (update indexes + refresh fields, then PDF export), and kills that process tree on timeout (see below).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

# UNO export script, executed by a Python interpreter that can `import uno` (on Debian/Docker that is the
# system /usr/bin/python3 from the `python3-uno` package — NOT the application's Python). It starts an
# isolated headless soffice, opens the DOCX, rebuilds every document index (the IC Note TOC) and refreshes
# all text fields twice so page numbers settle after the TOC grows, then exports the PDF (bookmarks on).
#
# Cleanup on hang/timeout, two layers:
#  1. Inside the script, a watchdog timer fires at the internal deadline (argv[5], below the caller's timeout)
#     and kills soffice's whole process tree — even when blocked in loading, refreshing or exporting.
#  2. The caller starts the script in its own session/process group (POSIX), which soffice inherits. On
#     timeout, and after every run as a sweep, the caller kills that entire group. On POSIX this reaps soffice
#     whatever the script did. On Windows the caller kills the process tree with `taskkill /T` while the script
#     is alive; a soffice tree orphaned by a script that died on its own is NOT guaranteed to be reaped there
#     (Windows uses the COM bridge in production; LibreOffice runs in the Linux Docker image).
UNO_EXPORT_TIMEOUT_S = 120.0  # caller-side hard timeout for the whole UNO export
UNO_SCRIPT_DEADLINE_S = 100.0  # script-side watchdog; must stay below UNO_EXPORT_TIMEOUT_S

UNO_DOCX_TO_PDF_SCRIPT = r"""
import os, signal, subprocess, sys, threading, time, uuid
from pathlib import Path

import uno
from com.sun.star.beans import PropertyValue

soffice, src, dst, profile_uri = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
deadline_s = float(sys.argv[5])
DEADLINE = time.monotonic() + deadline_s


def pv(name, value):
    p = PropertyValue()
    p.Name, p.Value = name, value
    return p


pipe = "auditor_lo_" + uuid.uuid4().hex
proc = subprocess.Popen(
    [soffice, "--headless", "--invisible", "--norestore", "--nodefault", "--nofirststartwizard",
     "-env:UserInstallation=" + profile_uri,
     "--accept=pipe,name=" + pipe + ";urp;StarOffice.ComponentContext"],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)


def _watchdog():
    # Deadline reached while (possibly) blocked inside a UNO call: kill soffice's tree, then exit non-zero.
    try:
        sys.stderr.write("UNO export exceeded %.0fs deadline; killing soffice\n" % deadline_s)
        sys.stderr.flush()
        if os.name == "posix" and os.getpgid(0) == os.getpid():
            # We lead our own group (caller used start_new_session): it holds only us + soffice's tree.
            os.killpg(os.getpid(), signal.SIGKILL)
        elif os.name == "posix":
            proc.kill()  # not a group leader: never signal a group we do not own
        else:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    finally:
        os._exit(124)


watchdog = threading.Timer(deadline_s, _watchdog)
watchdog.daemon = True
watchdog.start()
doc = None
try:
    local = uno.getComponentContext()
    resolver = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
    ctx = None
    while ctx is None:
        try:
            ctx = resolver.resolve("uno:pipe,name=" + pipe + ";urp;StarOffice.ComponentContext")
        except Exception:
            if time.monotonic() > DEADLINE or proc.poll() is not None:
                raise RuntimeError("could not connect to headless soffice over UNO")
            time.sleep(0.25)
    desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
    doc = desktop.loadComponentFromURL(uno.systemPathToFileUrl(str(Path(src).resolve())), "_blank", 0,
                                       (pv("Hidden", True),))
    if doc is None:
        raise RuntimeError("LibreOffice could not open the DOCX")
    for _ in range(2):  # pass 1 builds the TOC; pass 2 re-numbers after pagination settles
        indexes = doc.getDocumentIndexes()
        for i in range(indexes.getCount()):
            indexes.getByIndex(i).update()
        doc.getTextFields().refresh()
        doc.refresh()
    # writer_pdf_Export exports heading bookmarks by default; the exporter verifies them in the PDF.
    doc.storeToURL(uno.systemPathToFileUrl(str(Path(dst).resolve())), (pv("FilterName", "writer_pdf_Export"),))
finally:
    try:
        if doc is not None:
            doc.close(True)
    except Exception:
        pass
    proc.terminate()
    try:
        proc.wait(timeout=15)
    except Exception:
        proc.kill()
    watchdog.cancel()
"""


def kill_process_group(proc: subprocess.Popen) -> None:
    """Kill the UNO script's whole process group/tree (the script and the soffice it started)."""
    if os.name == "posix":
        import signal

        try:
            os.killpg(proc.pid, signal.SIGKILL)  # pgid == pid: started with start_new_session=True
        except (ProcessLookupError, PermissionError):
            pass  # group already gone
    else:
        if proc.poll() is None:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
            )
    try:
        proc.kill()
    except OSError:
        pass


def run_uno_export_script(uno_python: str, args: list[str]) -> None:
    """Run the UNO export script in its own process group; kill the whole group on timeout and afterwards."""
    popen_kwargs: dict[str, Any] = {}
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True
    else:
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(
        [uno_python, "-c", UNO_DOCX_TO_PDF_SCRIPT, *args, str(UNO_SCRIPT_DEADLINE_S)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        **popen_kwargs,
    )
    try:
        try:
            out, err = proc.communicate(timeout=UNO_EXPORT_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            kill_process_group(proc)
            try:
                proc.communicate(timeout=10)
            except Exception:
                pass
            raise RuntimeError(
                f"UNO export timed out after {UNO_EXPORT_TIMEOUT_S:.0f}s; its process group was killed"
            ) from None
    finally:
        # Sweep: on POSIX this reaps any soffice left in the group even after a normal or failed exit.
        kill_process_group(proc)
    if proc.returncode != 0:
        raise subprocess.CalledProcessError(proc.returncode, uno_python, output=out, stderr=err)


def find_uno_python(soffice_binary: str | None) -> str | None:
    """Return a Python interpreter that can `import uno`, or None (then the `--convert-to` fallback is used).

    Candidates: LibreOffice's bundled interpreter next to soffice (Windows/macOS installs), then the Debian
    system interpreter provided by `python3-uno` (Docker/Railway image).
    """
    candidates: list[str] = []
    if soffice_binary:
        prog_dir = Path(soffice_binary).resolve().parent
        candidates += [str(prog_dir / "python.exe"), str(prog_dir / "python")]
    candidates += ["/usr/bin/python3"]
    for cand in candidates:
        if not Path(cand).is_file():
            continue
        try:
            probe = subprocess.run([cand, "-c", "import uno"], capture_output=True, text=True, timeout=20)
        except Exception:
            continue
        if probe.returncode == 0:
            return cand
    return None
