"""Verify the UI/session boundary independently of device or LSL discovery."""

import csv
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from online.application import build_window, example
from online.capture import Capture, FINAL_WAIT_S

ROOT = Path(__file__).resolve().parents[1]
STATUS = SimpleNamespace(
    state="running", latest_time=100.0, sampling_rate=250, stream_name="Synthetic"
)


def read_events(folder):
    with next(folder.glob("*.csv")).open(encoding="utf8", newline="") as f:
        return list(csv.DictReader(f))


@pytest.fixture
def capture(tmp_path, monkeypatch):
    monkeypatch.setattr("pylsl.local_clock", lambda: 100.0)
    job = Capture(lambda *_: None, 0.05)
    job.start(tmp_path, ("C3",), STATUS, True)
    yield job
    job.finish()


def test_stop_immediately_after_enter_waits_for_the_next_sample(capture, monkeypatch):
    capture.samples(np.ones((2, 1)), np.array([100.0, 100.004]))
    assert capture.submit(100.0065, "睁眼", "wall", "manual")
    monkeypatch.setattr("pylsl.local_clock", lambda: 100.007)
    capture.request_stop()
    assert capture.finishing
    assert not capture.submit(100.0075, "stopped", "", "manual")
    capture.samples(np.ones((2, 1)), np.array([100.008, 100.012]))
    assert not capture.active and capture.message == ("saved", 3, 1, 0)
    (event,) = read_events(capture.last_folder)
    assert event["eeg_sample_position"] == "3"
    assert float(event["sample_delay_ms"]) == pytest.approx(1.5)


def test_stop_during_stall_preserves_enter_without_faking_a_sample(
    capture, monkeypatch
):
    capture.samples(np.ones((1, 1)), np.array([100.0]))
    capture.submit(100.03, "21", "wall", "manual")
    monkeypatch.setattr("pylsl.local_clock", lambda: 100.04)
    capture.request_stop()
    monkeypatch.setattr("pylsl.local_clock", lambda: 100.05 + FINAL_WAIT_S)
    capture.poll()
    assert capture.message == ("incomplete", 1, 1, 1)
    (event,) = read_events(capture.last_folder)
    assert float(event["lsl_time"]) == 100.03
    assert event["status"] == "unmatched"
    assert event["eeg_sample_position"] == event["sample_delay_ms"] == ""


def test_delayed_external_event_resolves_to_earlier_sample(capture):
    capture.samples(np.ones((3, 1)), np.array([100.0, 100.004, 100.008]))
    capture.submit(100.007, "test", "wall", "manual")
    capture.submit(100.002, "11", "", "lsl:cues")
    capture.finish()
    rows = read_events(capture.last_folder)
    assert [r["source"] for r in rows] == ["lsl:cues", "manual"]
    assert [r["eeg_sample_position"] for r in rows] == ["2", "3"]


def test_gap_marks_recording_incomplete_and_retains_elapsed_time(capture):
    capture.samples(np.ones((1, 1)), np.array([100.0]))
    capture.submit(100.002, "gap", "wall", "manual")
    capture.samples(np.ones((1, 1)), np.array([100.234]))
    capture.finish()
    assert capture.message == ("incomplete", 2, 1, 0)
    assert float(
        read_events(capture.last_folder)[0]["sample_delay_ms"]
    ) == pytest.approx(232)


def test_failure_to_create_folder_keeps_monitor_idle(tmp_path):
    bad = tmp_path / "file"
    bad.write_text("untouched")
    job = Capture(lambda *_: None, 0.05)
    job.start(bad, ("C3",), STATUS, False)
    assert not job.active and job.message[0] == "error"
    assert bad.read_text() == "untouched"


def test_paused_display_and_immediate_window_close(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = build_window(ROOT, tmp_path, example(), True, "zh")
    window.show()
    window._session.tick()
    window._draw()
    bar = window._record_bar
    bar.record_button.click()
    window._status._pause.click()
    assert window._paused
    QTest.qWait(150)
    bar.mark_button.click()
    bar.editor.setText("闭眼")
    QTest.keyClick(bar.editor, Qt.Key_Return)
    window.close()
    for _ in range(100):
        app.processEvents()
        if not window.isVisible():
            break
        QTest.qWait(30)
    assert not window.isVisible()
    job = window._session.capture
    assert not job.active
    assert job.last_folder.name.startswith("SIMULATED_")
    (event,) = read_events(job.last_folder)
    assert event["description"] == "闭眼" and event["status"] == "aligned"
    samples = np.fromfile(next(job.last_folder.glob("*.timestamps")), "<f8")
    assert len(samples) >= 20
    assert np.searchsorted(samples, float(event["lsl_time"])) + 1 == int(
        event["eeg_sample_position"]
    )
