# AJ370: This file is how an installed Trace PDF starts. "launcher.py [file.pdf]" opens the native desktop window (PySide6 / Qt,
# AJ371: see desktop/); a PDF path opens straight into Review & Takeoff. "launcher.py stop" closes a running copy (used by the uninstaller).
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUN = ROOT / "run"
PID_FILE = RUN / "trace_pdf.pid"


def stop():
    # AJ375: Ends the app and its PDF worker (/T = whole process tree) using the pid saved at start-up.
    if PID_FILE.exists():
        subprocess.run(["taskkill", "/PID", PID_FILE.read_text().strip(), "/T", "/F"], capture_output=True)
        PID_FILE.unlink(missing_ok=True)


def main():
    RUN.mkdir(exist_ok=True)
    if sys.executable.lower().endswith("pythonw.exe"):
        # AJ376: pythonw has no console, so warnings and tracebacks go to a log file instead of nowhere.
        sys.stdout = sys.stderr = open(RUN / "trace_pdf.log", "a", buffering=1, encoding="utf-8")
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "backend"))
    import time
    from app.core import isolated
    # Optional CPU-core mask for PCs with an unstable core (HKCU\Software\SKETS Studio\Trace PDF\cpu_affinity).
    # The PDF worker applies it again itself when it starts. Logged every start, so a missing mask shows in the log too.
    applied = isolated.apply_cpu_mask()
    mask = isolated.cpu_mask()
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} start: "
          + (f"CPU mask {mask:X} " + (f"applied ({isolated.CPU_MASK_HOW})" if applied else "COULD NOT be applied")
             if mask else "no CPU mask set (all cores)"), flush=True)
    from desktop.app import main as run_app
    # The pid file (used by "stop" above) is written by desktop.app.main once this copy is the running window, and removed
    # when it closes normally (9 Dec 2026). Written here, a second launch that only hands its PDF to the open window
    # replaced the running window's pid and then deleted the file, so "stop" (the uninstaller) could not end the app.
    code = 0
    try:
        code = run_app(sys.argv) or 0
    except BaseException:
        import traceback
        traceback.print_exc()   # into run\trace_pdf.log; leaving below would otherwise drop it unseen
        code = 1
    finally:
        # Leave at once: background render threads or a stuck PDF worker must never keep a window-less process alive.
        # TerminateProcess, not os._exit: Windows runs every DLL's exit code after os._exit, and PySide's crashed there.
        isolated.leave(code)


if __name__ == "__main__":  # AJ377: required: the PDF worker re-imports this file and must not open a second window.
    sys.exit(stop() if sys.argv[1:] == ["stop"] else main())
