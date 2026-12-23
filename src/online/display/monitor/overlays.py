"""Draw task markers and issue shading on a plot, reusing items between frames."""

import pyqtgraph as pg
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QGraphicsRectItem

from online.display.monitor.colors import MARKER_COLOR, issue_fill

SHADING_Z = -10  # behind the traces


class PlotOverlays:
    """Marker lines and shaded rectangles on one `PlotItem`.

    Items are created once and hidden when unused, so redrawing at 20 frames/s does
    not add and remove graphics items every frame.
    """

    def __init__(self, plot_item):
        """Attach to `plot_item`. Marker labels are drawn by `MarkerStrip`, not here."""
        self._plot = plot_item
        self._lines = []
        self._rects = []

    def set_markers(self, markers):
        """Show markers as dashed vertical lines.

        Args:
            markers: List of `(x, label)` with x in plot units (seconds before now).
        """
        while len(self._lines) < len(markers):
            self._lines.append(self._new_line())
        for line, (x, _) in zip(self._lines, markers):
            line.setValue(x)
            line.setVisible(True)
        for line in self._lines[len(markers) :]:
            line.setVisible(False)

    def set_shading(self, rects):
        """Show shaded rectangles.

        Args:
            rects: List of `(x0, x1, y0, y1, severity)` in plot units.
        """
        while len(self._rects) < len(rects):
            self._rects.append(self._new_rect())
        for item, (x0, x1, y0, y1, severity) in zip(self._rects, rects):
            item.setRect(QRectF(x0, y0, x1 - x0, y1 - y0))
            item.setBrush(QBrush(QColor(*issue_fill(severity))))
            item.setVisible(True)
        for item in self._rects[len(rects) :]:
            item.setVisible(False)

    def _new_line(self):
        pen = pg.mkPen(MARKER_COLOR, width=1, style=Qt.PenStyle.DashLine)
        line = pg.InfiniteLine(angle=90, pen=pen, movable=False)
        self._plot.addItem(line, ignoreBounds=True)
        return line

    def _new_rect(self):
        item = QGraphicsRectItem()
        item.setPen(pg.mkPen(None))
        item.setZValue(SHADING_Z)
        self._plot.addItem(item, ignoreBounds=True)
        return item
