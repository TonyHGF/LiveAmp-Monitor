"""Controls for recording EEG and entering manual markers without a modal dialog."""

from datetime import datetime

import pylsl
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QWidget


class _MarkerEditor(QLineEdit):
    """Timestamp a completed label on key down, independent of the draw timer."""

    submitted = Signal(float, str, str)

    def __init__(self):
        super().__init__()
        # Keep validation off the timing path. Never use editingFinished, which
        # also fires on a change of focus, or returnPressed, which can repeat.
        self._label = ""
        self._composing = False
        self.textChanged.connect(self._cache_label)

    def _cache_label(self, text):
        self._label = text.strip()

    def inputMethodEvent(self, event):  # noqa: N802
        """Leave candidate selection to the IME until the text is committed."""
        self._composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not event.isAutoRepeat() and not self._composing and self._label:
                timestamp = pylsl.local_clock()
                wall = datetime.now().astimezone().isoformat(timespec="microseconds")
                self.submitted.emit(timestamp, self._label, wall)
                self.clear()
            event.accept()
        elif event.key() == Qt.Key_Escape and not self._composing:
            self.clear()
            event.accept()
        else:
            super().keyPressEvent(event)


class RecordBar(QWidget):
    """Single-row recorder controls. The session owns the recording state."""

    start_requested = Signal()
    stop_requested = Signal()
    folder_requested = Signal()
    open_requested = Signal()
    marker_requested = Signal(float, str, str)

    def __init__(self, language="en"):
        super().__init__()
        self.record_button = QPushButton()
        self.status = QLabel()
        self.mark_button = QPushButton()
        self.editor = _MarkerEditor()
        self.folder_button = QPushButton()
        self.open_button = QPushButton()
        self._state = "waiting"
        self._path = ""
        self._samples = self._markers = self._seconds = 0
        self._last = ""
        self._layout_controls()
        self.record_button.clicked.connect(self._toggle)
        self.mark_button.clicked.connect(lambda: self.editor.setFocus())
        self.editor.submitted.connect(self._submit)
        self.folder_button.clicked.connect(self.folder_requested)
        self.open_button.clicked.connect(self.open_requested)
        self.set_language(language)

    def _layout_controls(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 0, 8, 4)
        layout.addWidget(self.record_button)
        layout.addWidget(self.status)
        layout.addSpacing(8)
        layout.addWidget(self.mark_button)
        layout.addWidget(self.editor, 1)
        layout.addSpacing(8)
        layout.addWidget(self.folder_button)
        layout.addWidget(self.open_button)
        self.editor.setMinimumWidth(120)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)

    def _toggle(self):
        if self._state == "ready":
            self.start_requested.emit()
        elif self._state == "recording":
            self.stop_requested.emit()

    def _submit(self, timestamp, label, wall):
        if self._state == "recording":
            self.marker_requested.emit(timestamp, label, wall)
            self._last = label
            self._placeholder()

    def _placeholder(self):
        if self._last:
            prompt = ("上次输入　" if self._zh else "Last entry  ·  ") + self._last
        else:
            prompt = (
                "输入标签，按回车打标" if self._zh else "Type a label and press Enter"
            )
        self.editor.setPlaceholderText(prompt)

    def set_language(self, language):
        """Translate the bar without changing an in-progress marker."""
        self._zh = language == "zh"
        self.folder_button.setText("选择目录" if self._zh else "Choose folder")
        self.open_button.setText("打开目录" if self._zh else "Open folder")
        self.mark_button.setText("打 marker" if self._zh else "Add marker")
        hint = (
            "按回车记录当前时刻，按 Esc 清空输入"
            if self._zh
            else "Enter marks the current time. Esc clears the draft."
        )
        self.mark_button.setToolTip(hint)
        self.editor.setToolTip(hint)
        self._refresh_controls()
        self._refresh_status()

    def _refresh_controls(self):
        active = self._state == "recording"
        finishing = self._state == "finishing"
        if active:
            text = "停止录制" if self._zh else "Stop recording"
        elif finishing:
            text = "正在保存…" if self._zh else "Finishing…"
        else:
            text = "开始录制" if self._zh else "Start recording"
        self.record_button.setText(text)
        self.record_button.setEnabled(active or self._state == "ready")
        self.folder_button.setEnabled(not active and not finishing)
        self.open_button.setEnabled(bool(self._path))
        self.folder_button.setToolTip(self._path)
        self.open_button.setToolTip(self._path)
        self.editor.setEnabled(active)
        self.mark_button.setEnabled(active)
        self._placeholder()

    def _refresh_status(self):
        minutes, seconds = divmod(self._seconds, 60)
        hours, minutes = divmod(minutes, 60)
        if self._state == "recording":
            prefix = '<b style="color:#d53b38">● REC</b>'
        elif self._state == "finishing":
            prefix = "收尾中" if self._zh else "Saving"
        elif self._state == "ready":
            prefix = "就绪" if self._zh else "Ready"
        else:
            prefix = "等待脑电" if self._zh else "Waiting"
        count = f"{self._markers} 个标记" if self._zh else f"Markers {self._markers}"
        self.status.setText(f"{prefix}　{hours:02}:{minutes:02}:{seconds:02}　{count}")
        unit = "个采样点" if self._zh else "samples"
        self.status.setToolTip(f"{self._samples:,} {unit}\n{self._path}")

    def update_state(self, state, samples, markers, rate, path):
        """Display sample duration in seconds, marker count and destination path.

        The clock reflects recorded samples divided by the nominal rate in Hz.
        No timer, redraw or button click contributes to a marker's timestamp.
        """
        path = str(path) if path is not None else ""
        seconds = int(samples / rate) if rate else 0
        changed = self._state != state or self._path != path
        redraw = changed or self._seconds != seconds or self._markers != markers
        if self._state != state and "recording" in (self._state, state):
            self._last = ""
            self.editor.clear()
        self._state, self._path = state, path
        self._samples, self._markers, self._seconds = samples, markers, seconds
        if changed:
            self._refresh_controls()
        if redraw:
            self._refresh_status()
