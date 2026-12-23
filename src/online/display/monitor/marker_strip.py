"""A strip under the EEG plot's time axis: one arrow and one label per task marker."""

import pyqtgraph as pg
from PySide6.QtGui import QFontMetrics

from online.display.monitor.colors import MARKER_COLOR

LANES = 3  # label rows; markers closer than their label width go to the next row
LANE_HEIGHT_PX = 22  # one line of label text plus a little air
ARROW_SPACE_PX = 14  # room for the arrow heads above the first label row
ARROW_SIZE_PX = 10
LABEL_GAP_PX = 8  # free space required between two labels in one row
# Arrow heads are centered half their size below the strip's top, so their tips touch
# it, right under the time axis.
ARROW_Y = -ARROW_SIZE_PX / 2 / LANE_HEIGHT_PX
LABEL_TOP_Y = -ARROW_SPACE_PX / LANE_HEIGHT_PX  # lane k spans [top - k - 1, top - k]
LABEL_FILL = "w"  # opaque label background hides stems of other markers passing behind
LABEL_Z = 10  # labels above stems


class MarkerStrip(pg.PlotWidget):
    """Marker arrows pointing up at the time axis, labels stacked in rows below.

    Shares its x range with the EEG plot (`setXLink`), so each arrow sits under its
    dashed marker line. Items are reused between frames.
    """

    def __init__(self, eeg_plot):
        """Build an empty strip whose x axis follows `eeg_plot` (a `PlotWidget`)."""
        super().__init__()
        self.setXLink(eeg_plot)
        self.setMouseEnabled(x=False, y=False)
        self.setMenuEnabled(False)
        self.hideButtons()
        self.hideAxis("left")
        self.hideAxis("bottom")
        self.setFixedHeight(ARROW_SPACE_PX + LANES * LANE_HEIGHT_PX)
        self.setYRange(LABEL_TOP_Y - LANES, 0, padding=0)
        pen = pg.mkPen(MARKER_COLOR, width=1)
        self._stems = pg.PlotDataItem(pen=pen, connect="pairs")
        self._arrows = pg.ScatterPlotItem(
            symbol="t1", size=ARROW_SIZE_PX, pen=pen, brush=pg.mkBrush(MARKER_COLOR)
        )
        self.addItem(self._stems)
        self.addItem(self._arrows)
        self._labels = []

    def set_markers(self, markers):
        """Draw `markers`, a list of `(x, label)` with x in seconds before now."""
        lanes = self._lanes(markers)
        self._arrows.setData([x for x, _ in markers], [ARROW_Y] * len(markers))
        stems_x, stems_y = [], []
        for (x, _), lane in zip(markers, lanes):
            stems_x += [x, x]
            stems_y += [ARROW_Y, LABEL_TOP_Y - lane]
        self._stems.setData(stems_x, stems_y)
        while len(self._labels) < len(markers):
            self._labels.append(self._new_label())
        for item, (x, label), lane in zip(self._labels, markers, lanes):
            # At the moment of entry the text would extend past the right edge.
            # Keep the stem on the real time and anchor its text inward.
            left, right = self.getPlotItem().viewRange()[0]
            item.setAnchor(
                (
                    1.0
                    if x > right - (right - left) * 0.20
                    else 0.0
                    if x < left + (right - left) * 0.20
                    else 0.5,
                    0,
                )
            )
            item.setText(label if len(label) <= 35 else label[:34] + "…")
            item.setToolTip(label)
            item.setPos(x, LABEL_TOP_Y - lane)
            item.setVisible(True)
        for item in self._labels[len(markers) :]:
            item.setVisible(False)

    def _lanes(self, markers):
        """Row of each label: the first row where it does not overlap the previous one.

        Labels are centered on their marker. When all rows are taken, the row that
        frees up first is reused, so labels may then overlap.
        """
        seconds_per_px = self._seconds_per_pixel()
        metrics = QFontMetrics(self.font())
        lane_ends = [float("-inf")] * LANES
        lanes = [0] * len(markers)
        for index in sorted(range(len(markers)), key=lambda i: markers[i][0]):
            x, label = markers[index]
            half = (
                (metrics.horizontalAdvance(label) + LABEL_GAP_PX) / 2 * seconds_per_px
            )
            free = [k for k in range(LANES) if lane_ends[k] <= x - half]
            lane = free[0] if free else min(range(LANES), key=lane_ends.__getitem__)
            lane_ends[lane] = x + half
            lanes[index] = lane
        return lanes

    def _seconds_per_pixel(self):
        """Width of one screen pixel in seconds, from the shared x range."""
        (low, high), _ = self.getPlotItem().viewRange()
        return (high - low) / max(self.getPlotItem().vb.width(), 1)

    def _new_label(self):
        item = pg.TextItem(color=MARKER_COLOR, anchor=(0.5, 0), fill=LABEL_FILL)
        item.setZValue(LABEL_Z)
        self.addItem(item, ignoreBounds=True)
        return item
