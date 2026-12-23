"""Entry point for the portable Windows build and source installations."""

import argparse
import os
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))


def report_failure(folder, detail):
    """Make a windowed Python error visible even with no console attached."""
    if sys.stderr:
        sys.stderr.write(detail)
    message = detail.splitlines()[-1]
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "startup-error.log"
        path.write_text(detail, encoding="utf-8")
        message += f"\n\n{path}"
    except OSError:
        pass
    if sys.platform == "win32" and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, message, "LiveAmp Monitor", 0x10)


def main():
    parser = argparse.ArgumentParser(description="LiveAmp Monitor")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="Preview synthetic EEG.")
    mode.add_argument(
        "--self-test", action="store_true", help="Run an offline GUI check and exit."
    )
    args = parser.parse_args()
    folder = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "LiveAmp-Monitor"
    if args.self_test:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    try:
        os.environ["PYQTGRAPH_QT_LIB"] = "PySide6"
        from tools.windows_dlls import load_system_icu

        load_system_icu()
        from online.application import run

        if args.self_test:
            with tempfile.TemporaryDirectory(prefix="LiveAmp-") as temp:
                return run(ROOT, Path(temp), report_failure, self_test=True)
        folder.mkdir(parents=True, exist_ok=True)
        return run(ROOT, folder, report_failure, demo=args.demo)
    except Exception:
        report_failure(folder, traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
