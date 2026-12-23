"""Top bar: connection state, stream details, span, pause and language."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton

from online.display.monitor.colors import ERROR_COLOR, OK_COLOR, WARNING_COLOR
from online.display.monitor.texts import LANGUAGES, text

STATE_COLORS = {
    "running": OK_COLOR,
    "waiting": WARNING_COLOR,
    "stalled": ERROR_COLOR,
    "config_error": ERROR_COLOR,
}


class StatusBar(QFrame):
    """Shows `SessionStatus` and holds the controls that affect the whole window."""

    span_changed = Signal(float)
    pause_toggled = Signal(bool)
    language_changed = Signal(str)

    def __init__(self, spans_s, span_s, language):
        super().__init__()
        self._language = language
        self._state = QLabel()
        self._stream = QLabel()
        self._time = QLabel()
        self._markers = QLabel()
        for label in (self._stream, self._markers):
            label.setTextFormat(Qt.PlainText)
            label.setMinimumWidth(36)
            label.setMaximumWidth(350)
        self._span_label = QLabel()
        self._span = QComboBox()
        for span in spans_s:
            self._span.addItem(f"{span:g} s", float(span))
        self._span.setCurrentIndex(max(self._span.findData(float(span_s)), 0))
        self._span.currentIndexChanged.connect(
            lambda: self.span_changed.emit(self._span.currentData())
        )
        self._pause = QPushButton()
        self._pause.setCheckable(True)
        self._pause.toggled.connect(self._on_pause)
        self._language_box = QComboBox()
        for code, name in LANGUAGES.items():
            self._language_box.addItem(name, code)
        self._language_box.setCurrentIndex(self._language_box.findData(language))
        self._language_box.currentIndexChanged.connect(
            lambda: self.language_changed.emit(self._language_box.currentData())
        )
        self._lay_out()
        self.set_language(language)

    def _lay_out(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        for widget in (self._state, self._stream, self._time, self._markers):
            layout.addWidget(widget)
            layout.addSpacing(12)
        layout.addStretch(1)
        for widget in (self._span_label, self._span, self._pause, self._language_box):
            layout.addWidget(widget)

    def set_language(self, language):
        """Redraw the fixed texts in `language`."""
        self._language = language
        self._span_label.setText(text(language, "span"))
        self._on_pause(self._pause.isChecked(), emit=False)

    def show_status(self, status):
        """Update from a `SessionStatus`."""
        color = STATE_COLORS[status.state]
        self._state.setText(
            f"<b style='color:{color}'>● {text(self._language, status.state)}</b>"
        )
        if status.channel_count:
            self._stream.setText(
                f"{status.stream_name} · {status.channel_count} ch · "
                f"{status.sampling_rate:g} Hz"
            )
        else:
            self._stream.setText(status.stream_name)
        self._stream.setToolTip(self._stream.text())
        self._time.setText(
            text(self._language, "lsl_time", time=status.latest_time)
            if status.latest_time is not None
            else ""
        )
        if status.marker_streams:
            names = ", ".join(status.marker_streams)
            self._markers.setText(text(self._language, "markers_on", names=names))
        else:
            self._markers.setText(text(self._language, "markers_off"))
        self._markers.setToolTip(self._markers.text())

    def _on_pause(self, paused, emit=True):
        self._pause.setText(text(self._language, "resume" if paused else "pause"))
        if emit:
            self.pause_toggled.emit(paused)
