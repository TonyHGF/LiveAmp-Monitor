"""The monitor window: status bar, EEG, topomaps, power panels and outputs.

The recording controls send commands to a `MonitorSession`. A timer redraws the views every
`display.draw_s`. External tasks can publish markers via LSL. Choices made in the window (language, span, unit,
power panels, bands, Laplacian) are remembered between runs with `QSettings`.
"""

import json
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import QSettings, QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from online.display.monitor.eeg_view import EEGView
from online.display.monitor.outputs_view import OutputsView
from online.display.monitor.power_view import PowerView
from online.display.monitor.record_bar import RecordBar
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
        self._destinations = QSettings(
            str(settings_path.parent / "recording.ini"), QSettings.Format.IniFormat
        )
        self._record_dir = Path(
            self._destinations.value("folder", str(settings_path.parent / "recordings"))
        )
        self._closing = False
        self._notice = None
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
        self._record_bar = RecordBar(self._language)
        self._record_bar.start_requested.connect(self._start_recording)
        self._record_bar.stop_requested.connect(self._stop_recording)
        self._record_bar.marker_requested.connect(self._session.manual_marker)
        self._record_bar.folder_requested.connect(self._choose_folder)
        self._record_bar.open_requested.connect(self._open_folder)
        self._record_notice = QLabel()
        self._record_notice.setTextFormat(Qt.PlainText)
        self._record_notice.setWordWrap(True)
        self._record_notice.hide()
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
        layout.addWidget(self._record_bar)
        layout.addWidget(self._record_notice)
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
        compact = height < 1040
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
        """Display pause leaves capture, the controls and the status running."""
        self._status.show_status(self._session.status)
        self._refresh_recording()
        self._outputs.refresh()
        if self._paused:
            return
        self._eeg.refresh(self._span_s)
        self._power.refresh(self._span_s)
        if self._draws % self._display["topomap_every"] == 0:
            self._topomaps.refresh()
        self._draws += 1

    def _start_recording(self):
        self._session.start_recording(self._record_dir)
        self._refresh_recording()

    def _stop_recording(self):
        self._session.capture.request_stop()
        self._refresh_recording()

    def _choose_folder(self):
        if self._session.capture.active:
            return
        title = "选择录制目录" if self._language == "zh" else "Choose recording folder"
        path = QFileDialog.getExistingDirectory(self, title, str(self._record_dir))
        if path:
            self._record_dir = Path(path)
            self._destinations.setValue("folder", path)
            self._destinations.sync()
            self._session.capture.last_folder = None
            self._session.capture.message = None
            self._refresh_recording()

    def _open_folder(self):
        path = self._session.capture.last_folder or self._record_dir
        try:
            path.mkdir(exist_ok=True, parents=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                raise OSError(str(path))
        except OSError as exc:
            QMessageBox.warning(self, "LiveAmp Monitor", str(exc))

    def _refresh_recording(self):
        capture = self._session.capture
        status = self._session.status
        if capture.active:
            state = "finishing" if capture.finishing else "recording"
        else:
            ready = status.state == "running" and status.latest_time is not None
            state = "ready" if ready else "waiting"
        self._record_bar.update_state(
            state,
            *capture.counts,
            status.sampling_rate,
            capture.last_folder or self._record_dir,
        )
        if self._notice != capture.message:
            self._notice = capture.message
            self._show_result()
        if self._closing and not capture.active:
            self._closing = False
            QTimer.singleShot(0, self.close)

    def _show_result(self):
        if not self._notice:
            self._record_notice.hide()
            return
        zh = self._language == "zh"
        kind, *result = self._notice
        color = "#08736b" if kind == "saved" else "#bd3f28"
        self._record_notice.setStyleSheet(f"color: {color}; padding: 1px 8px;")
        if kind == "error":
            message = (
                "录制失败，请检查保存目录和磁盘空间。"
                if zh
                else "Recording failed. Check the folder and free space. "
            ) + result[0]
        else:
            samples, markers, missing = result
            name = self._session.capture.last_folder.name
            message = (
                f"已保存　{name}　每通道 {samples:,} 点　{markers} 个标记"
                if zh
                else f"Saved  {name}  ·  {samples:,} samples per channel  ·  {markers} markers"
            )
            if kind == "incomplete":
                message += (
                    "　录制不完整，请检查采样时间戳和事件表。"
                    if zh
                    else "  Incomplete recording. Check timestamps and events."
                )
            if missing:
                message += (
                    f" {missing} 个标记未匹配脑电。"
                    if zh
                    else f" {missing} unmatched markers."
                )
        self._record_notice.setText(message)
        self._record_notice.show()

    def _set_span(self, span_s):
        self._span_s = span_s

    def _set_paused(self, paused):
        self._paused = paused

    def _retranslate(self, language):
        self._language = language
        self._show_result()
        self.setWindowTitle("LiveAmp Monitor  ·  " + text(language, "window_title"))
        self._name_tabs()
        for view in (
            self._status,
            self._record_bar,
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
        if self._session.capture.active:
            # Leave both Qt timers running while final samples are in flight.
            self._closing = True
            event.ignore()
            self._stop_recording()
            return
        self._timer.stop()
        self._save_choices()
        self._session.close()
        super().closeEvent(event)
