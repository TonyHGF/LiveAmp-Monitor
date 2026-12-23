"""Live EEG traces, one row per channel, with markers and issue shading.

Marker lines cross the traces; their arrows and labels sit under the time axis.
"""

import pyqtgraph as pg
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from online.display.monitor.colors import channel_color, issue_color
from online.display.monitor.marker_strip import MarkerStrip
from online.display.monitor.overlays import PlotOverlays
from online.display.monitor.power_view import display_name
from online.display.monitor.texts import text

LABEL_MARGIN = 0.07  # fraction of the span kept free on the left for channel names
ROW_HALF_HEIGHT = 0.5


class EEGView(QWidget):
    """Draws `session.eeg(span)`: rows top to bottom in scalp order (front to back,
    then left to right; `ten_ten.scalp_order`).

    A channel's row is centered at `y = -row`; `uv_per_div` µV moves a trace by one
    row. Times are shown as seconds before the newest sample. With "show Laplacian"
    every row shows that channel's local Laplacian instead, named `C3 Lap-4` (or
    `Fpz raw` for a channel with too few neighbors); issue shading stays on the
    electrode's own row.
    """

    def __init__(
        self, session, channel_order, uv_choices, uv_per_div, raw, laplacian, language
    ):
        super().__init__()
        self._session = session
        self._order = list(channel_order)
        self._language = language
        self._title = QLabel()
        self._mode = QComboBox()
        self._mode.addItem("", False)
        self._mode.addItem("", True)
        self._mode.setCurrentIndex(1 if raw else 0)
        self._laplacian = QCheckBox()
        self._laplacian.setChecked(bool(laplacian))
        self._scale_label = QLabel()
        self._scale = QComboBox()
        for value in uv_choices:
            self._scale.addItem(f"{value:g}", float(value))
        self._scale.setCurrentIndex(max(self._scale.findData(float(uv_per_div)), 0))
        self._plot = pg.PlotWidget()
        self._plot.setMouseEnabled(x=False, y=False)
        self._plot.setMenuEnabled(False)
        self._plot.hideButtons()
        self._plot.hideAxis("left")
        self._overlays = PlotOverlays(self._plot.getPlotItem())
        self._marker_strip = MarkerStrip(self._plot)
        self._curves = {}
        self._labels = {}
        self._lay_out()
        self.set_language(language)

    def _lay_out(self):
        header = QHBoxLayout()
        header.addWidget(self._title)
        header.addStretch(1)
        for widget in (self._mode, self._laplacian, self._scale_label, self._scale):
            header.addWidget(widget)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(header)
        # No gap between the plot and the marker strip: together they read as one
        # white panel, with the event labels under the time axis.
        panel = QVBoxLayout()
        panel.setSpacing(0)
        panel.addWidget(self._plot, 1)
        panel.addWidget(self._marker_strip)
        layout.addLayout(panel, 1)

    def set_language(self, language):
        """Redraw the fixed texts in `language`."""
        self._language = language
        self._title.setText(f"<b>{text(language, 'eeg')}</b>")
        self._mode.setItemText(0, text(language, "filtered"))
        self._mode.setItemText(1, text(language, "raw"))
        self._laplacian.setText(text(language, "show_lap"))
        self._scale_label.setText(text(language, "uv_per_div"))
        self._plot.setLabel("bottom", text(language, "time_axis"))

    def settings(self):
        """Choices to remember between sessions."""
        return {
            "raw": self._mode.currentData(),
            "laplacian": self._laplacian.isChecked(),
            "uv_per_div": self._scale.currentData(),
        }

    def refresh(self, span_s):
        """Redraw the latest `span_s` seconds."""
        names = self._session.channel_names
        latest = self._session.status.latest_time
        if not names or latest is None:
            return
        rows = self._rows(names)
        samples, times = self._session.eeg(
            span_s, raw=self._mode.currentData(), laplacian=self._laplacian.isChecked()
        )
        x = times - latest
        scale = self._scale.currentData()
        for row, name in enumerate(rows):
            column = names.index(name)
            self._curve(name).setData(x, samples[:, column] / scale - row)
        self._draw_labels(rows, span_s)
        self._draw_overlays(rows, span_s, latest)
        margin = span_s * LABEL_MARGIN
        self._plot.setXRange(-span_s - margin, 0, padding=0)
        self._plot.setYRange(-len(rows) + ROW_HALF_HEIGHT, ROW_HALF_HEIGHT, padding=0)

    def _rows(self, names):
        """Channels in scalp order, then any not listed in the order."""
        return [n for n in self._order if n in names] + [
            n for n in names if n not in self._order
        ]

    def _curve(self, name):
        if name not in self._curves:
            pen = pg.mkPen(channel_color(name, self._order), width=1)
            curve = self._plot.plot(pen=pen)
            curve.setDownsampling(auto=True, method="peak")
            curve.setClipToView(True)
            self._curves[name] = curve
        return self._curves[name]

    def _draw_labels(self, rows, span_s):
        """Channel names at the left, in the issue color while an issue is active."""
        active = {
            key.split(":", 1)[1]: sev for key, sev, _ in self._session.active_issues()
        }
        x = -span_s * (1 + LABEL_MARGIN)
        for row, name in enumerate(rows):
            if name not in self._labels:
                self._labels[name] = pg.TextItem(anchor=(0, 0.5))
                self._plot.addItem(self._labels[name], ignoreBounds=True)
            color = (
                issue_color(active[name])
                if name in active
                else channel_color(name, self._order)
            )
            n_neighbors = len(self._session.laplacian_neighbors.get(name, ()))
            label = display_name(name, self._laplacian.isChecked(), n_neighbors)
            self._labels[name].setHtml(f"<b style='color:{color}'>{label}</b>")
            self._labels[name].setPos(x, -row)

    def _draw_overlays(self, rows, span_s, latest):
        markers = [(t - latest, label) for t, label in self._session.markers(span_s)]
        self._overlays.set_markers(markers)
        self._marker_strip.set_markers(markers)
        shading = []
        for span in self._session.issue_spans(span_s):
            if span.target not in rows:
                continue
            row = rows.index(span.target)
            start = max(span.start, latest - span_s) - latest
            end = (latest if span.end is None else span.end) - latest
            shading.append(
                (
                    start,
                    end,
                    -row - ROW_HALF_HEIGHT,
                    -row + ROW_HALF_HEIGHT,
                    span.severity,
                )
            )
        self._overlays.set_shading(shading)
