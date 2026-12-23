"""Opt-in recording check with a synthetic LSL outlet and the offscreen Qt UI.

Run with the portable Python from the source checkout. The test requires no
device and keeps the recording in a temporary directory.
"""

import csv
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path
from threading import Event, Thread

import numpy as np
import pylsl

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from tools.windows_dlls import load_system_icu  # noqa: E402

load_system_icu()
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from online.application import build_window, example  # noqa: E402

RATE = 250
CHUNK = 5
LABEL = "左手 A"


def publish(cap, stop):
    """Use a fixed sample clock, independent of UI and thread scheduling."""
    name = cap["stream_name"]
    labels = list(cap["electrodes"])
    count = len(labels)
    info = pylsl.StreamInfo(name, "EEG", count, RATE, "float32", name)
    info.set_channel_labels(labels)
    info.set_channel_units(["uV"] * count)
    outlet = pylsl.StreamOutlet(info)
    start = pylsl.local_clock()
    sent = 0
    while not stop.is_set():
        last = start + (sent + CHUNK - 1) / RATE
        if stop.wait(max(0, last - pylsl.local_clock())):
            break
        t = np.arange(sent, sent + CHUNK) / RATE
        # Distinct offsets let us check the file contains raw EEG in input order.
        samples = np.arange(count) * 100 + 10 * np.sin(2 * np.pi * 10 * t[:, None])
        outlet.push_chunk(samples.astype(np.float32), timestamp=last)
        sent += CHUNK


def wait_ms(duration):
    """Pump Qt and regularly release the GIL to the synthetic publisher."""
    deadline = time.monotonic() + duration / 1000
    while time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)


def record(window):
    """Open the editor, deliberately delay, then bracket the actual Enter press."""
    deadline = time.monotonic() + 15
    while window._session.status.latest_time is None:
        assert time.monotonic() < deadline, window._session.log_lines
        wait_ms(25)
    bar = window._record_bar
    bar.start_requested.emit()
    wait_ms(250)
    assert bar.mark_button.isEnabled(), window._session.log_lines
    bar.mark_button.click()
    click = pylsl.local_clock()
    assert bar.editor.isVisible()
    bar.editor.setText(LABEL)
    wait_ms(1650)
    assert not window._session.markers(5), "A draft was published before Enter."
    before = pylsl.local_clock()
    QTest.keyClick(bar.editor, Qt.Key.Key_Return)
    after = pylsl.local_clock()
    wait_ms(250)
    ((live_time, live_text),) = window._session.markers(5)
    assert before <= live_time <= after and live_text == LABEL
    bar.stop_requested.emit()
    deadline = time.monotonic() + 5
    while bar.editor.isEnabled() or not bar.record_button.isEnabled():
        assert time.monotonic() < deadline, window._session.log_lines
        wait_ms(25)
    return click, before, after, live_time


def verify(folder, count, click, before, after, live_time):
    """Compare the recorded manual event with the first sample at or after Enter."""
    (path,) = folder.rglob("*.csv")
    with path.open(encoding="utf-8-sig", newline="") as file:
        (event,) = [row for row in csv.DictReader(file) if row["source"] == "manual"]
    assert event["description"] == LABEL and event["status"] == "aligned", event
    stamp = float(event["lsl_time"])
    assert before <= stamp <= after, (before, stamp, after)
    assert stamp == live_time
    assert stamp - click >= 1.5, "The event was timestamped before Enter."

    times = np.fromfile(path.with_suffix(".timestamps"), "<f8")
    raw = np.fromfile(path.with_suffix(".eeg"), "<f4").reshape(-1, count)
    assert raw.shape == (len(times), count) and len(times) >= RATE * 1.5
    assert np.all(np.diff(times) > 0)
    np.testing.assert_allclose(np.diff(raw, axis=1), 100, atol=0.001)
    index = int(np.searchsorted(times, stamp))
    assert 0 < index < len(times)
    assert times[index - 1] < stamp <= times[index]
    assert int(event["eeg_sample_position"]) == index + 1
    markers = path.with_suffix(".vmrk").read_text(encoding="utf-8-sig")
    (comment,) = [line for line in markers.splitlines() if "=Comment," in line]
    assert comment.split(",")[1:3] == [LABEL, str(index + 1)], comment
    print(
        f"PASS: {len(times)} samples x {count} channels, one manual marker, "
        f"click to Enter {stamp - click:.3f} s, "
        f"Enter bracket {(after - before) * 1000:.3f} ms, sample {index + 1}, "
        f"sample minus Enter {(times[index] - stamp) * 1000:.3f} ms."
    )


def test_recording_loop():
    app = QApplication([])
    cap = example()
    cap["stream_name"] = "LiveAmp-Recording-Test-" + uuid.uuid4().hex
    stop = Event()
    publisher = Thread(target=publish, args=(cap, stop))
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        window = build_window(ROOT, folder, cap, False, "zh")
        window._record_dir = folder / "recordings"
        # Ignore unrelated marker outlets even if another experiment is running.
        window._session._marker_names = ()
        publisher.start()
        try:
            window.show()
            timing = record(window)
            verify(window._record_dir, len(cap["electrodes"]), *timing)
        finally:
            window.close()
            if window._session._stream is not None:
                window._session._stream.inlet.close_stream()
            stop.set()
            publisher.join()
            app.processEvents()


if __name__ == "__main__":
    test_recording_loop()
