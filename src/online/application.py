"""Set up one EEG monitor with optional recording and per-user preferences."""

import hashlib
import sys
import traceback
from datetime import datetime
from functools import partial

import yaml
from PySide6.QtCore import QLocale, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QDialog

from analysis.preprocessing.laplacian import laplacian_neighbors
from online.demo import DemoSource
from online.display.monitor.monitor import MonitorWindow
from online.display.montage_picker import EXAMPLE_16, NUMBERED, MontagePicker
from online.features import compute
from online.outputs_log import new_log_path
from online.session import MonitorSession
from tools.cap_check import CapConfig, check_cap
from tools.config import load_config
from tools.ten_ten import head_position

APP = "LiveAmp Monitor"
DEMO = "DEMO · Synthetic EEG"


def example():
    """Return a synthetic source description independent of the user's live setup."""
    return {
        "stream_name": DEMO,
        "electrodes": {f"EEG 1_{i}": name for i, name in enumerate(EXAMPLE_16, 1)},
        "positions": {name: list(head_position(name)) for name in EXAMPLE_16},
        "ignored": [],
    }


def choose(folder, language, self_test):
    """Let the user verify the input order. Never save a demo as a live device."""
    path = folder / "montage.yaml"
    saved = load_config(path) if path.is_file() else {}
    picker = MontagePicker(
        saved.get("stream_name", ""),
        saved.get("pattern", NUMBERED),
        list(saved.get("electrodes", {}).values()) or EXAMPLE_16,
        language,
    )
    if self_test:
        QTimer.singleShot(80, picker._demo.click)
    if picker.exec() != QDialog.Accepted:
        return None
    if picker.demo:
        return example(), True, picker.language
    name, electrodes, positions = picker.cap()
    cap = dict(
        stream_name=name,
        pattern=picker.label_pattern,
        electrodes=electrodes,
        positions={key: list(xy) for key, xy in positions.items()},
        ignored=saved.get("ignored", []) if saved.get("stream_name") == name else [],
    )
    problems = check_cap(cap, path.name, APP)
    if problems:
        raise ValueError(" ".join(p.found for p in problems))
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        yaml.safe_dump(cap, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    tmp.replace(path)
    return cap, False, picker.language


def make_session(settings, markers, folder, cap, demo=False):
    """Preserve the selected montage and adapt only the default plotted channels."""
    names = tuple(cap["electrodes"].values())
    neighbors = laplacian_neighbors(names, settings["laplacian"]["min_neighbors"])
    panels = settings["display"]["power_panels"]
    preferred = list(dict.fromkeys(p["channel"] for p in panels))
    spare = [name for name in names if name not in preferred]
    replacements = {
        key: (spare.pop(0) if spare else names[i % len(names)])
        for i, key in enumerate(preferred)
        if key not in names
    }
    for panel in panels:
        if panel["channel"] not in names:
            panel["channel"] = replacements[panel["channel"]]
    return MonitorSession(
        CapConfig(cap, str(folder / "montage.yaml"), APP),
        settings,
        markers,
        partial(
            compute, mu_band=tuple(settings["mu_power"]["band"]), neighbors=neighbors
        ),
        neighbors,
        new_log_path(folder / "logs", datetime.now()),
        demo_source=DemoSource(names) if demo else None,
    )


def build_window(root, folder, cap, demo, language):
    """Build the original signal displays and isolate preferences by layout."""
    settings = load_config(root / "configs" / "session.yaml")
    markers = load_config(root / "configs" / "markers.yaml")
    if demo:
        settings["display"]["default_uv_per_div"] = 50
    session = make_session(settings, markers, folder, cap, demo)
    layout = ",".join(session.cap_electrodes).encode("ascii")
    key = "demo" if demo else "live-" + hashlib.sha256(layout).hexdigest()[:16]
    window = MonitorWindow(
        session,
        settings["display"],
        settings["pipeline"]["filter_hz"],
        settings["spectrum"]["view_hz"],
        settings["log_lines_kept"],
        folder / f"{key}.ini",
        language,
    )
    timer = QTimer(window)
    timer.timeout.connect(session.tick)
    timer.start(round(settings["update_s"] * 1000))
    return window


def check_window(window):
    """Exercise the actual timers, trace data and scalp maps without a device."""
    import csv

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    session = window._session
    data, times = session.eeg(5, raw=False)
    if len(times) < 1200 or data.shape != (len(times), 16) or not session.markers(10):
        raise RuntimeError("Synthetic signal or marker input failed.")
    window._draw()
    maps = window._topomaps
    if any(panel._image.image is None for panel in (maps._self_map, maps._channel_map)):
        raise RuntimeError("The scalp maps did not render.")
    if window.grab().isNull() or not window._power._panels[0]._curve.xData.size:
        raise RuntimeError("The monitor did not render.")
    # Self-test sessions use a temporary settings directory and synthetic data.
    bar = window._record_bar
    bar.record_button.click()
    bar.mark_button.click()
    bar.editor.setText("test")
    QTest.qWait(150)
    QTest.keyClick(bar.editor, Qt.Key_Return)
    bar.record_button.click()
    for _ in range(50):
        if not session.capture.active:
            break
        QTest.qWait(20)
    if session.capture.active or session.capture.last_folder is None:
        raise RuntimeError("The demo recording could not finish.")
    event_file = next(session.capture.last_folder.glob("*.csv"))
    with event_file.open(encoding="utf-8", newline="") as events:
        (event,) = list(csv.DictReader(events))
    if event["status"] != "aligned" or event["description"] != "test":
        raise RuntimeError("The demo Enter marker did not match a sample.")
    if sys.stdout:
        print(
            "PASS: picker, demo, 16 EEG channels, power, both maps, recording and Enter marker."
        )
    window.close()


def run(root, folder, report_failure, demo=False, self_test=False):
    """Run the picker and the monitor in a single Qt application."""
    app = QApplication([APP])
    app.setApplicationName(APP)
    app.setStyle("Fusion")
    if (root / "monitor.ico").exists():
        app.setWindowIcon(QIcon(str(root / "monitor.ico")))
    app.setQuitOnLastWindowClosed(False)

    def crash(kind, exc, tb):
        report_failure(folder, "".join(traceback.format_exception(kind, exc, tb)))
        app.exit(1)

    sys.excepthook = crash
    preference = folder / "language.txt"
    language = "zh" if QLocale.system().language() == QLocale.Chinese else "en"
    if preference.exists():
        language = "zh" if preference.read_text(encoding="utf8") == "zh" else "en"
    if demo:
        cap = example()
    else:
        selection = choose(folder, language, self_test)
        if selection is None:
            return 0
        cap, demo, language = selection
    window = build_window(root, folder, cap, demo, language)
    app.setQuitOnLastWindowClosed(True)
    if self_test:
        window.resize(1440, 950)
        window.show()
        QTimer.singleShot(1300, lambda: check_window(window))
        QTimer.singleShot(15000, lambda: app.exit(2))
    else:
        window.showMaximized()
    result = app.exec()
    # The last Qt window can also be closed by the OS or a fatal slot error.
    session = window._session
    if session.capture.active:
        session.capture.finish(interrupted=True)
    if not self_test:
        preference.write_text(window._language, encoding="utf8")
    return result
