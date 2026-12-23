"""Exercise the launcher without a display, an amplifier or any network requests."""

import os
from unittest.mock import Mock

import pytest

from tools.windows_dlls import load_system_icu


@pytest.fixture(scope="module")
def picker_class():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    load_system_icu()
    from PySide6.QtWidgets import QApplication
    from online.display.montage_picker import MontagePicker

    app = QApplication.instance() or QApplication([])
    yield MontagePicker
    app.processEvents()


def test_demo_works_without_live_settings(picker_class):
    picker = picker_class("", "bad pattern", [], language="zh")
    assert picker.language == "zh"
    assert not picker._save.isEnabled()
    picker._demo.click()
    assert picker.demo and picker.result() == picker_class.DialogCode.Accepted


def test_changes_require_rechecking_physical_order(picker_class):
    picker = picker_class("", "EEG 1_{n}", ["C4", "C3"])
    picker._confirm.click()
    assert not picker._save.isEnabled()
    picker._stream.setEditText("Example stream")
    assert not picker._save.isEnabled()
    picker._confirm.click()
    assert picker._save.isEnabled()
    name, electrodes, positions = picker.cap()
    assert name == "Example stream"
    assert electrodes == {"EEG 1_1": "C4", "EEG 1_2": "C3"}
    assert list(positions) == ["C4", "C3"]
    picker._pattern.setEditText("{name}")
    assert picker.label_pattern == "{name}"
    assert not picker._save.isEnabled()
    assert picker.cap()[1] == {"C4": "C4", "C3": "C3"}
    picker._clear.click()
    picker._confirm.click()
    assert not picker._save.isEnabled()
    picker._example.click()
    assert not picker._confirm.isChecked()
    assert len(picker.cap()[1]) == 16
    picker._confirm.click()
    picker._save.click()
    assert picker.result() == picker_class.DialogCode.Accepted and not picker.demo


@pytest.mark.parametrize("bad", ["", "EEG", "{n}{n}", "{n} {oops}", "{n}{"])
def test_invalid_templates_cannot_start(picker_class, bad):
    picker = picker_class("Example", bad, ["Cz"])
    picker._confirm.click()
    assert not picker._save.isEnabled()


def test_scan_skips_markers_and_blocks_ambiguous_stream(picker_class, monkeypatch):
    resolver = Mock()
    monkeypatch.setattr("pylsl.ContinuousResolver", lambda: resolver)
    eeg, marker = Mock(), Mock()
    eeg.name.return_value = "Example stream"
    eeg.channel_count.return_value = 2
    eeg.nominal_srate.return_value = 250
    marker.nominal_srate.return_value = 0
    resolver.results.return_value = [marker, eeg]
    picker = picker_class("", "{name}", ["C3", "C4"])
    picker._scan.click()
    picker._finish_scan()
    assert picker._stream.count() == 1
    assert picker.cap()[0] == "Example stream"
    assert "250 Hz" in picker._info.text()
    picker._confirm.click()
    assert picker._save.isEnabled()
    resolver.results.return_value = [eeg, eeg]
    picker._scan.click()
    picker._finish_scan()
    picker._confirm.click()
    assert not picker._save.isEnabled()
    assert "Duplicate" in picker._info.text()
