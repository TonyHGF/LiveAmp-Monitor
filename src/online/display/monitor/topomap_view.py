"""The two topomaps: each channel against its own past (A) and against the others (B).

The session supplies band power, the
`analysis.topomap` functions turn it into dB, and this view only draws. Both maps
cover the whole 10-10 head; positions without a value are 0 dB. Map A can
use the channels' local Laplacians. Map B cannot (channels shown raw in Lap mode would
shift its median); instead its channels can be left out, e.g. a high-power Fpz.
"""

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QRectF
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from analysis.topomap import (
    MIN_ELECTRODES,
    channel_relative_db,
    head_values,
    self_relative_db,
    topomap_grid,
)
from online.display.monitor.power_view import BandSpinBoxes
from online.display.monitor.colors import CHANNEL_MAP_COLORS, SELF_MAP_COLORS
from online.display.monitor.texts import text
from tools.ten_ten import ALL_NAMES, head_position, scalp_order

HEAD_CIRCLE_POINTS = 100
NOSE = ((-0.1, 0.99), (0.0, 1.12), (0.1, 0.99))
VIEW_LIMIT = 1.2  # head radius 1 plus room for the nose
ELECTRODE_SIZE = 5
COLOR_STOPS = (0.0, 0.5, 1.0)  # low, zero, high of a diverging map
HEAD = {name: head_position(name) for name in ALL_NAMES}


class TopomapPanel(QWidget):
    """One head map: a title, a band, a color bar fixed at ±`range_db`, and either a
    Laplacian check box (map A) or a channel menu (map B)."""

    def __init__(self, setting, limits_hz, colors, range_db, channels=None):
        """Build the panel.

        Args:
            setting: `{"band": [low, high], "laplacian": bool, "excluded": [names]}`
                (missing keys: no Laplacian, nothing excluded), or just `[low, high]`
                (the form saved before these options existed).
            limits_hz: `pipeline.filter_hz`, the band limits.
            colors: Low, zero and high colors of the diverging map.
            range_db: Color scale end, ±dB.
            channels: The cap's electrodes for a channel menu (map B), or `None` for
                a Laplacian check box instead (map A).
        """
        super().__init__()
        setting = _topomap_setting(setting)
        self._title = QLabel()
        self._band = BandSpinBoxes(setting["band"], limits_hz)
        self._laplacian = None
        self._channel_actions = {}
        if channels is None:
            self._laplacian = QCheckBox("Lap")
            self._laplacian.setChecked(bool(setting["laplacian"]))
            choice = self._laplacian
        else:
            choice = self._channel_menu(channels, setting["excluded"])
        self._note = QLabel()
        self._plot = pg.PlotWidget()
        self._plot.setMouseEnabled(x=False, y=False)
        self._plot.setMenuEnabled(False)
        self._plot.hideButtons()
        self._plot.hideAxis("left")
        self._plot.hideAxis("bottom")
        self._plot.setAspectLocked(True)
        self._plot.setRange(
            xRange=(-VIEW_LIMIT, VIEW_LIMIT),
            yRange=(-VIEW_LIMIT, VIEW_LIMIT),
            padding=0,
        )
        self._image = pg.ImageItem()
        self._plot.addItem(self._image)
        self._draw_head()
        self._electrodes = pg.ScatterPlotItem(
            size=ELECTRODE_SIZE, pen=pg.mkPen("k"), brush=pg.mkBrush("w")
        )
        self._plot.addItem(self._electrodes)
        color_map = pg.ColorMap(pos=COLOR_STOPS, color=list(colors))
        self._color_bar = pg.ColorBarItem(
            values=(-range_db, range_db), colorMap=color_map, interactive=False
        )
        self._color_bar.setImageItem(self._image, insert_in=self._plot.getPlotItem())
        self._plot.getPlotItem().layout.setContentsMargins(0, 8, 0, 8)
        header = QHBoxLayout()
        for widget in (self._band, choice):
            header.addWidget(widget)
        header.addStretch(1)
        header.addWidget(self._note)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._title)
        layout.addLayout(header)
        layout.addWidget(self._plot, 1)

    def _channel_menu(self, channels, excluded):
        """A button opening one check box per channel; checked channels are mapped."""
        button = QToolButton()
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(button)
        for name in scalp_order(channels):
            action = menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(name not in excluded)
            self._channel_actions[name] = action
        button.setMenu(menu)
        self._channel_button = button
        return button

    def set_channels_text(self, label):
        """Label of the channel menu button, if this panel has one."""
        if self._channel_actions:
            self._channel_button.setText(label)

    @property
    def excluded(self):
        """Channels unchecked in the channel menu (map B); empty for map A."""
        return [name for name, a in self._channel_actions.items() if not a.isChecked()]

    def _draw_head(self):
        angle = np.linspace(0, 2 * np.pi, HEAD_CIRCLE_POINTS)
        pen = pg.mkPen("k", width=1.5)
        self._plot.plot(np.cos(angle), np.sin(angle), pen=pen)
        self._plot.plot([p[0] for p in NOSE], [p[1] for p in NOSE], pen=pen)

    def set_title(self, title):
        """Title naming the map's quantity and unit."""
        self._title.setText(f"<b>{title}</b>")

    def band(self):
        """The chosen `(low, high)` in Hz."""
        return self._band.band()

    @property
    def laplacian(self):
        """`True` to map the channels' local Laplacians (map A only)."""
        return self._laplacian is not None and self._laplacian.isChecked()

    def setting(self):
        """The panel's choices, in the form `__init__` takes."""
        setting = {"band": list(self._band.band())}
        if self._laplacian is not None:
            setting["laplacian"] = self.laplacian
        else:
            setting["excluded"] = self.excluded
        return setting

    def show_values(self, values_db, names, resolution, empty_note):
        """Draw `values_db` `(C,)` in dB at electrodes `names`, over the whole head.

        Every other 10-10 position, and any channel with NaN, is 0 dB and gets no
        dot. With fewer than `MIN_ELECTRODES` channels left, the map is cleared and
        shows `empty_note`.
        """
        finite = np.isfinite(values_db)
        if finite.sum() < MIN_ELECTRODES:
            self.show_empty(empty_note)
            return
        names = [name for name, keep in zip(names, finite) if keep]
        values_db = np.asarray(values_db)[finite]
        grid = topomap_grid(head_values(values_db, names), ALL_NAMES, HEAD, resolution)
        # ImageItem indexes [x, y]; the grid is [y, x].
        self._image.setImage(grid.T, autoLevels=False)
        # The rect maps image pixels to head coordinates; it needs the image's size.
        self._image.setRect(QRectF(-1, -1, 2, 2))
        self._electrodes.setData(
            [HEAD[n][0] for n in names], [HEAD[n][1] for n in names]
        )
        self._note.setText("")

    def show_empty(self, note):
        """Clear the map (grey head) and show `note`, e.g. while a reference builds."""
        self._image.clear()
        self._electrodes.setData([], [])
        self._note.setText(note)


class TopomapView(QWidget):
    """Map A and map B side by side, each with its own band."""

    def __init__(self, session, maps, limits_hz, display, language):
        """Build both maps.

        Args:
            session: The `MonitorSession` to read band power from.
            maps: Settings of map A, then map B, in the form `TopomapPanel` takes.
            limits_hz: `pipeline.filter_hz`, the band choices' limits.
            display: The `display` section of `session.yaml` (topomap keys).
            language: Interface language code.
        """
        super().__init__()
        self._session = session
        self._language = language
        self._now_s = display["topomap_now_s"]
        self._reference_s = display["topomap_self_reference_s"]
        self._resolution = display["topomap_resolution"]
        self._self_map = TopomapPanel(
            maps[0],
            limits_hz,
            SELF_MAP_COLORS,
            display["topomap_self_range_db"],
        )
        self._channel_map = TopomapPanel(
            maps[1],
            limits_hz,
            CHANNEL_MAP_COLORS,
            display["topomap_channel_range_db"],
            channels=session.cap_electrodes,
        )
        self._title = QLabel()
        row = QHBoxLayout()
        row.addWidget(self._self_map, 1)
        row.addWidget(self._channel_map, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._title)
        layout.addLayout(row, 1)
        self.set_language(language)

    def set_language(self, language):
        """Redraw the fixed texts in `language`."""
        self._language = language
        self._title.setText(f"<b>{text(language, 'topomap')}</b>")
        times = {"now": self._now_s, "seconds": self._reference_s}
        self._self_map.set_title(text(language, "self_map", **times))
        self._channel_map.set_title(text(language, "channel_map", now=self._now_s))
        self._channel_map.set_channels_text(text(language, "channels"))

    def settings(self):
        """Choices to remember between sessions."""
        return {"topomaps": [self._self_map.setting(), self._channel_map.setting()]}

    def refresh(self):
        """Redraw both maps from the frames of the latest `topomap_now_s`."""
        names = list(self._session.channel_names)
        if not names:
            return
        self._refresh_self_map(names)
        excluded = self._channel_map.excluded
        self._refresh_channel_map([n for n in names if n not in excluded])

    def _refresh_self_map(self, names):
        columns = [self._session.channel_names.index(n) for n in names]
        panel = self._self_map
        query = self._session.band_power_frames
        args = {"band": panel.band(), "laplacian": panel.laplacian}
        now = query(span_s=self._now_s, **args)
        past = query(span_s=self._reference_s, offset_s=self._now_s, **args)
        building = text(self._language, "reference_building")
        if now is None or past is None:
            panel.show_empty(building)
            return
        columns, names = _valid_channels(columns, names, now, past)
        if len(columns) < MIN_ELECTRODES:
            panel.show_empty("")
            return
        values = self_relative_db(now[:, columns], past[:, columns])
        panel.show_values(values, names, self._resolution, building)

    def _refresh_channel_map(self, names):
        """Map B over the checked channels only; never Laplacian."""
        panel = self._channel_map
        columns = [self._session.channel_names.index(n) for n in names]
        now = self._session.band_power_frames(
            span_s=self._now_s, band=panel.band(), laplacian=False
        )
        if now is None or not columns:
            panel.show_empty("")
            return
        columns, names = _valid_channels(columns, names, now)
        if len(columns) < MIN_ELECTRODES:
            panel.show_empty("")
            return
        values = channel_relative_db(now[:, columns])
        panel.show_values(values, names, self._resolution, "")


def _valid_channels(columns, names, *frames):
    """Omit flat electrodes from both the map and its reference statistic."""
    valid = [
        (column, name)
        for column, name in zip(columns, names)
        if all(np.all(np.isfinite(f[:, column]) & (f[:, column] > 0)) for f in frames)
    ]
    return [c for c, _ in valid], [n for _, n in valid]


def _topomap_setting(setting):
    """A map setting as a dict; a bare `[low, high]` (saved earlier) is its band."""
    defaults = {"laplacian": False, "excluded": []}
    if isinstance(setting, dict):
        return defaults | setting
    return defaults | {"band": list(setting)}
