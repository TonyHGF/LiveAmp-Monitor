"""Offscreen recording controls and keyboard timing. No amplifier is needed."""

from datetime import datetime
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QInputMethodEvent, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from online.display.monitor.record_bar import RecordBar


@pytest.fixture
def bar(tmp_path):
    app = QApplication.instance() or QApplication([])
    widget = RecordBar()
    widget.update_state("recording", 2500, 0, 250, tmp_path)
    widget.show()
    app.processEvents()
    yield widget
    widget.close()
    app.processEvents()


def test_buttons_and_session_states(bar, tmp_path):
    events = []
    bar.start_requested.connect(lambda: events.append("start"))
    bar.stop_requested.connect(lambda: events.append("stop"))
    bar.folder_requested.connect(lambda: events.append("choose"))
    bar.open_requested.connect(lambda: events.append("open"))
    bar.update_state("waiting", 0, 0, 0, tmp_path)
    assert not bar.editor.isEnabled() and not bar.record_button.isEnabled()
    assert not bar.mark_button.isEnabled()
    bar.record_button.click()
    bar.folder_button.click()
    bar.open_button.click()
    bar.update_state("ready", 0, 0, 250, tmp_path)
    bar.record_button.click()
    bar.update_state("recording", 15250, 3, 250, tmp_path)
    assert "00:01:01" in bar.status.text()
    assert "Markers 3" in bar.status.text()
    bar.folder_button.click()
    bar.editor.setText("draft")
    bar.record_button.click()
    bar.update_state("finishing", 15250, 3, 250, tmp_path)
    assert not bar.editor.isEnabled() and not bar.editor.text()
    assert not bar.record_button.isEnabled()
    assert not bar.folder_button.isEnabled()
    assert events == ["choose", "open", "start", "stop"]


def test_markers_use_enter_time_and_keep_focus(bar, monkeypatch):
    clock = Mock(side_effect=[451.125, 452.75])
    monkeypatch.setattr("pylsl.local_clock", clock)
    events = []
    bar.marker_requested.connect(lambda *event: events.append(event))
    QTest.mouseClick(bar.mark_button, Qt.LeftButton)
    assert bar.editor.hasFocus()
    bar.editor.setText("  left grip  ")
    bar.mark_button.click()
    clock.assert_not_called()
    QTest.keyClick(bar.editor, Qt.Key_Return)
    assert bar.editor.hasFocus() and not bar.editor.text()
    assert "left grip" in bar.editor.placeholderText()
    bar.editor.setText("右手")
    bar.set_language("zh")
    assert bar.mark_button.text() == "打 marker"
    QTest.keyClick(bar.editor, Qt.Key_Enter, Qt.KeypadModifier)
    assert [event[:2] for event in events] == [(451.125, "left grip"), (452.75, "右手")]
    for _, _, wall in events:
        parsed = datetime.fromisoformat(wall)
        assert parsed.tzinfo is not None
        assert parsed.isoformat(timespec="microseconds") == wall
    assert clock.call_count == 2


def test_no_marker_on_focus_change_escape_empty_or_repeat(bar, monkeypatch):
    clock = Mock(return_value=8.25)
    monkeypatch.setattr("pylsl.local_clock", clock)
    events = []
    bar.marker_requested.connect(lambda *event: events.append(event))
    bar.mark_button.click()
    bar.editor.setText("draft")
    bar.record_button.setFocus()
    bar.mark_button.click()
    repeat = QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier, "\r", True)
    QApplication.sendEvent(bar.editor, repeat)
    assert bar.editor.text() == "draft"
    QTest.keyClick(bar.editor, Qt.Key_Escape)
    assert not bar.editor.text()
    QTest.keyClick(bar.editor, Qt.Key_Return)
    bar.editor.setText("   ")
    QTest.keyClick(bar.editor, Qt.Key_Enter)
    assert not events
    clock.assert_not_called()


def test_enter_during_ime_composition_does_not_submit_partial_label(bar, monkeypatch):
    clock = Mock(return_value=103.27)
    monkeypatch.setattr("pylsl.local_clock", clock)
    events = []
    bar.marker_requested.connect(lambda *event: events.append(event))
    bar.mark_button.click()
    bar.editor.setText("左")
    QApplication.sendEvent(bar.editor, QInputMethodEvent("shou", []))
    QTest.keyClick(bar.editor, Qt.Key_Return)
    clock.assert_not_called()
    commit = QInputMethodEvent()
    commit.setCommitString("手")
    QApplication.sendEvent(bar.editor, commit)
    QTest.keyClick(bar.editor, Qt.Key_Return)
    assert [event[:2] for event in events] == [(103.27, "左手")]
