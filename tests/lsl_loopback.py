"""Run an opt-in synthetic LSL test on a new, uniquely named pair of streams.

This program briefly publishes generated EEG and two string cues. It never
opens a device. Run it from the source checkout with Python or the bundled
interpreter. The ordinary demo avoids the network entirely.
"""

import os
import sys
import tempfile
import time
import uuid
from pathlib import Path

import numpy as np
import pylsl

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from tools.windows_dlls import load_system_icu  # noqa: E402

load_system_icu()
from PySide6.QtWidgets import QApplication  # noqa: E402

from online.application import example, make_session  # noqa: E402
from online.display.montage_picker import MontagePicker, NUMBERED  # noqa: E402
from tools.config import load_config  # noqa: E402


def test_loop():
    """Discover both streams, exercise clock sync, unit conversion and channel order."""
    app = QApplication([])
    prefix = "LiveAmp-Test-" + uuid.uuid4().hex
    cap = example()
    cap["stream_name"] = prefix
    labels = list(cap["electrodes"])
    count = len(labels)
    rate = 250
    eeg_info = pylsl.StreamInfo(prefix, "EEG", count, rate, "float32", prefix)
    eeg_info.set_channel_labels(labels[::-1])
    eeg_info.set_channel_units(["mV"] * count)
    eeg = pylsl.StreamOutlet(eeg_info)
    marker_name = prefix + "-cues"
    marker_info = pylsl.StreamInfo(marker_name, "Markers", 1, 0, "string", marker_name)
    markers = pylsl.StreamOutlet(marker_info)
    picker = MontagePicker("", NUMBERED, cap["electrodes"].values())
    picker._scan.click()
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline and picker._timer.isActive():
        app.processEvents()
        time.sleep(0.025)
    assert picker._stream.findText(prefix) >= 0, "Scan did not discover the EEG outlet"
    settings = load_config(ROOT / "configs/session.yaml")
    codes = load_config(ROOT / "configs/markers.yaml")
    codes.update(stream_name=marker_name, app_stream_name=prefix + "-unused")
    with tempfile.TemporaryDirectory() as tmp:
        session = make_session(settings, codes, Path(tmp), cap)
        start = time.monotonic()
        sent, cues = 0, 0
        initial_timestamp = None
        while time.monotonic() - start < 20:
            session.tick()
            if eeg.have_consumers():
                t = np.arange(sent, sent + 10) / rate
                # Channel N has a sine wave with amplitude N µV, sent as mV.
                data = np.sin(2 * np.pi * 10 * t[:, None]) * np.arange(count, 0, -1)
                if initial_timestamp is None:
                    initial_timestamp = pylsl.local_clock() - 10 / rate
                # Emulate a hardware sample clock, independent of Windows scheduling.
                eeg.push_chunk(
                    (data / 1000).astype(np.float32),
                    timestamp=initial_timestamp + (sent + 9) / rate,
                )
                sent += 10
                if markers.have_consumers() and sent >= (cues + 1) * 200 and cues < 2:
                    markers.push_sample(
                        [("11", "21")[cues]],
                        timestamp=initial_timestamp + (sent - 1) / rate,
                    )
                    cues += 1
            if sent >= 700 and len(session.markers(10)) >= 2:
                break
            if initial_timestamp is None:
                time.sleep(0.01)
            else:
                time.sleep(
                    max(0, initial_timestamp + (sent + 10) / rate - pylsl.local_clock())
                )
        values, times = session.eeg(10, raw=True)
        assert len(times) >= 500 and np.all(np.diff(times) > 0), session.log_lines
        np.testing.assert_allclose(
            np.ptp(values, axis=0) / 2, np.arange(1, count + 1), rtol=0.01
        )
        assert [m.split()[0] for _, m in session.markers(10)] == ["11", "21"]
        assert session.spectrum("C3", False)[1].size
        session.close()
        print(
            f"PASS: scan, {len(times)} samples, {count} channels, µV, order, spectrum and 2 cues."
        )


if __name__ == "__main__":
    test_loop()
