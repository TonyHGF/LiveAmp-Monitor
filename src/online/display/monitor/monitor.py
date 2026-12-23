"""The monitor window: status bar, EEG, topomaps, power panels and outputs.

The window only reads from a `MonitorSession`; a draw timer redraws the views every
`display.draw_s`. External tasks can publish markers via LSL. Choices made in the window (language, span, unit,
power panels, bands, Laplacian) are remembered between runs with `QSettings`.
"""

import json

import pyqtgraph as pg
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMainWindow,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from online.display.monitor.eeg_view import EEGView
from online.display.monitor.outputs_view import OutputsView
from online.display.monitor.power_view import PowerView
from online.display.monitor.status_bar import StatusBar
from online.display.monitor.texts import text
from online.display.monitor.topomap_view import TopomapView
from tools.ten_ten import scalp_order

SETTINGS_KEY = "choices"
DEFAULT_LANGUAGE = "en"
MS_PER_S = 1000
EEG_STRETCH = 17
TOPOMAP_STRETCH = 10
TOP_ROW_STRETCH = 3
POWER_STRETCH = 2


class MonitorWindow(QMainWindow):
    """Main window of the live monitor."""

    def __init__(
        self,
        session,
        display,
        filter_hz,
        view_hz,
        log_lines_kept,
        settings_path,
        language,
    ):
        """Build the views.

        Args:
            session: The `MonitorSession` to draw.
            settings_path: Per-user preferences file for this layout.
            language: Language selected in the setup window.
            display: The `display` section of `session.yaml`.
            filter_hz: `pipeline.filter_hz`, the band choices' limits in Hz.
            view_hz: `spectrum.view_hz`, the power panels' frequency-view x range
                in Hz.
            log_lines_kept: How many log lines the outputs view keeps.
        """
        super().__init__()
        pg.setConfigOptions(background="w", foreground="k", antialias=False)
        self._session = session
        self._display = display
        self._settings = QSettings(str(settings_path), QSettings.Format.IniFormat)
        saved = self._load_choices()
        self._language = language or saved.get("language", DEFAULT_LANGUAGE)
        self._span_s = float(saved.get("span_s", display["default_span_s"]))
        self._paused = False
        self._draws = 0
        self._build_views(saved, filter_hz, view_hz, log_lines_kept)
        self._lay_out()
        self._retranslate(self._language)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._draw)
        self._timer.start(int(display["draw_s"] * MS_PER_S))

    def _build_views(self, saved, filter_hz, view_hz, log_lines_kept):
        display = self._display
        # Front to back, then left to right; empty while the cap file has errors.
        channel_order = scalp_order(self._session.cap_electrodes)
        self._status = StatusBar(display["spans_s"], self._span_s, self._language)
        self._status.span_changed.connect(self._set_span)
        self._status.pause_toggled.connect(self._set_paused)
        self._status.language_changed.connect(self._retranslate)
        self._eeg = EEGView(
            self._session,
            channel_order,
            display["uv_per_div"],
            saved.get("uv_per_div", display["default_uv_per_div"]),
            saved.get("raw", False),
            saved.get("laplacian", False),
            self._language,
        )
        self._power = PowerView(
            self._session,
            saved.get("power_panels", display["power_panels"]),
            channel_order,
            filter_hz,
            view_hz,
            saved.get("unit", "db"),
            self._language,
            display["spectrum_every"],
        )
        self._topomaps = TopomapView(
            self._session,
            saved.get("topomaps", display["topomaps"]),
            filter_hz,
            display,
            self._language,
        )
        self._outputs = OutputsView(self._session, log_lines_kept, self._language)

    def _lay_out(self):
        self._signal = QWidget()
        top = QHBoxLayout(self._signal)
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self._eeg, EEG_STRETCH)
        top.addWidget(self._topomaps, TOPOMAP_STRETCH)
        # Leave a line per visible trace even on a laptop or a high-DPI display.
        n = len(self._session.cap_electrodes)
        self._eeg._plot.setMinimumHeight(45 + max(8, n) * self.fontMetrics().height())
        self._pages = (self._signal, self._power, self._outputs)
        self._tabs = QTabWidget()
        self._tabs.setDocumentMode(True)
        self._content = QVBoxLayout()
        self._content.setContentsMargins(0, 0, 0, 0)
        self._content.addWidget(self._tabs)
        self._compact = None
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        body.setLayout(self._content)
        area.setWidget(body)
        layout = QVBoxLayout()
        layout.addWidget(self._status)
        layout.addWidget(area, 1)
        central = QWidget()
        central.setLayout(layout)
        self.setCentralWidget(central)
        self._set_layout(self.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_content"):
            self._set_layout(event.size().height())

    def _set_layout(self, height):
        compact = height < 1000
        if compact == self._compact:
            return
        self._compact = compact
        if compact:
            for page in self._pages:
                self._content.removeWidget(page)
                self._tabs.addTab(page, "")
            self._tabs.show()
            self._name_tabs()
        else:
            self._tabs.clear()
            self._tabs.hide()
            for page, stretch in zip(self._pages, (TOP_ROW_STRETCH, POWER_STRETCH, 0)):
                self._content.addWidget(page, stretch)
                page.show()

    def _name_tabs(self):
        for i, key in enumerate(("eeg", "power", "outputs")):
            self._tabs.setTabText(i, text(self._language, key))

    def _draw(self):
        """Redraw everything; while paused only the status and outputs move on."""
        self._status.show_status(self._session.status)
        self._outputs.refresh()
        if self._paused:
            return
        self._eeg.refresh(self._span_s)
        self._power.refresh(self._span_s)
        if self._draws % self._display["topomap_every"] == 0:
            self._topomaps.refresh()
        self._draws += 1

    def _set_span(self, span_s):
        self._span_s = span_s

    def _set_paused(self, paused):
        self._paused = paused

    def _retranslate(self, language):
        self._language = language
        self.setWindowTitle("LiveAmp Monitor  ·  " + text(language, "window_title"))
        self._name_tabs()
        for view in (
            self._status,
            self._eeg,
            self._power,
            self._topomaps,
            self._outputs,
        ):
            view.set_language(language)

    def _load_choices(self):
        stored = self._settings.value(SETTINGS_KEY, "")
        try:
            return json.loads(stored) if stored else {}
        except (ValueError, TypeError):
            return {}

    def _save_choices(self):
        choices = {"language": self._language, "span_s": self._span_s}
        choices |= self._eeg.settings()
        choices |= self._power.settings()
        choices |= self._topomaps.settings()
        self._settings.setValue(SETTINGS_KEY, json.dumps(choices))
        self._settings.sync()

    def closeEvent(self, event):  # noqa: N802 (Qt override)
        """Remember the choices and end the session's log."""
        self._timer.stop()
        self._save_choices()
        self._session.close()
        super().closeEvent(event)
