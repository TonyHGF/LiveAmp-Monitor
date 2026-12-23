"""Power panels: a grid of small plots, each showing one channel over time or frequency.

Time view: the band power of a channel over the current span. Frequency view: the
channel's mean spectrum over the last `spectrum.average_s`, drawn over
`spectrum.view_hz` only (very low frequencies are not of interest). Each panel chooses
an electrode of the cap or its local Laplacian, named by how many neighbors it uses
(`C3 Lap-4`; `Fpz raw` when it has too few and shows its own signal). All
numbers come from the session; this view only draws.

Each panel chooses its y range, separately for each view and unit: automatic, or
fixed by the experimenter (in dB a symmetric `±limit`, linear `0…limit`). In
frequency view, automatic panels share one y range, so no spectrum is rescaled
against another; in time view each automatic panel scales itself. With a fixed
range, the trace is clipped at the edge, each point beyond it gets a triangle on
that edge (▲ above, ▼ below), and the panel header shows the true extreme.
"""

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from online.display.monitor.colors import channel_color
from online.display.monitor.overlays import PlotOverlays
from online.display.monitor.texts import text
from tools.units import DB_PER_DECADE, db_to_power

GRID_COLUMNS = 2
SHADING_LIMIT = 1e12  # covers any y range, so a shaded span fills the plot height
LAP_PREFIX = "Lap-"
RAW_SUFFIX = "raw"
TIME, FREQUENCY = "time", "frequency"
TRACE_WIDTH = 1.5
PLOT_MIN_HEIGHT = 90
Y_PADDING = 0.05  # fraction of the shared y range added above and below
UNITS = {  # (view, in dB) -> axis unit
    (TIME, True): "dB re 1 µV²",
    (TIME, False): "µV²",
    (FREQUENCY, True): "dB re 1 µV²/Hz",
    (FREQUENCY, False): "µV²/Hz",
}
AUTO = 0.0  # spin box value meaning "automatic y range"
# Per (view, unit): spin box (maximum, step, decimals, prefix, suffix) of the y limit.
# Band power (µV²) runs far higher than a density (µV²/Hz), hence the larger range.
Y_LIMIT_BOXES = {
    (TIME, "db"): (80.0, 5.0, 0, "±", " dB"),
    (TIME, "uv2"): (10000.0, 10.0, 0, "", " µV²"),
    (FREQUENCY, "db"): (80.0, 5.0, 0, "±", " dB"),
    (FREQUENCY, "uv2"): (1000.0, 1.0, 1, "", " µV²/Hz"),
}
OVERFLOW_SYMBOL_SIZE = 7
ABOVE_SYMBOL, BELOW_SYMBOL = "t1", "t"  # pyqtgraph: triangle up, triangle down
ABOVE_MARK, BELOW_MARK = "▲", "▼"


class BandSpinBoxes(QWidget):
    """Two integer spin boxes `low`–`high` Hz, kept so that low < high."""

    def __init__(self, band, limits_hz):
        super().__init__()
        low, high = int(limits_hz[0]), int(limits_hz[1])
        self.low = QSpinBox()
        self.low.setRange(low, high - 1)
        self.high = QSpinBox()
        self.high.setRange(low + 1, high)
        self.low.setValue(int(band[0]))
        self.high.setValue(int(band[1]))
        self.low.valueChanged.connect(self._keep_low_below_high)
        self.high.valueChanged.connect(self._keep_high_above_low)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.low)
        layout.addWidget(QLabel("–"))
        layout.addWidget(self.high)
        layout.addWidget(QLabel("Hz"))

    def band(self):
        """The chosen `(low, high)` in Hz."""
        return (self.low.value(), self.high.value())

    def _keep_low_below_high(self, value):
        if value >= self.high.value():
            self.high.setValue(value + 1)

    def _keep_high_above_low(self, value):
        if value <= self.low.value():
            self.low.setValue(value - 1)


class YLimitBox(QDoubleSpinBox):
    """Spin box of a panel's y limit, holding one value per view and unit.

    The lowest value, `AUTO`, shows as "Auto" and means an automatic range.
    """

    def __init__(self, limits, view, unit):
        """Build the box.

        Args:
            limits: Remembered limits, e.g. `{"time": {"uv2": 500.0}, "frequency":
                {"db": 20.0}}`; a missing view or unit means `AUTO`.
            view: `"time"` or `"frequency"`, the view shown first.
            unit: `"db"` or `"uv2"`, the unit shown first.
        """
        super().__init__()
        self._limits = {
            key: float((limits.get(key[0]) or {}).get(key[1], AUTO))
            for key in Y_LIMIT_BOXES
        }
        self._current = (view, unit)
        self.setMinimum(AUTO)
        self.set_mode(view, unit)
        self.valueChanged.connect(self._remember)

    def set_mode(self, view, unit):
        """Fit the box to `view` and `unit` and show their limit."""
        maximum, step, decimals, prefix, suffix = Y_LIMIT_BOXES[(view, unit)]
        self._current = (view, unit)
        self.blockSignals(True)
        self.setDecimals(decimals)
        self.setMaximum(maximum)
        self.setSingleStep(step)
        self.setPrefix(prefix)
        self.setSuffix(suffix)
        self.setValue(self._limits[(view, unit)])
        self.blockSignals(False)

    def limits(self):
        """The limits, in the form `__init__` takes."""
        nested = {view: {} for view, _ in Y_LIMIT_BOXES}
        for (view, unit), limit in self._limits.items():
            nested[view][unit] = limit
        return nested

    def fixed_range(self):
        """`(low, high)` of the fixed range in the current view and unit, or `None`
        (automatic)."""
        limit = self._limits[self._current]
        if limit == AUTO:
            return None
        return (-limit, limit) if self._current[1] == "db" else (0.0, limit)

    def _remember(self, value):
        self._limits[self._current] = value


def display_name(channel, laplacian, n_neighbors):
    """Name shown for a channel: `C3`; in Lap mode `C3 Lap-4` with the number of
    neighbors its Laplacian uses, or `Fpz raw` when it has none and shows itself."""
    if not laplacian:
        return channel
    return (
        f"{channel} {LAP_PREFIX}{n_neighbors}"
        if n_neighbors
        else f"{channel} {RAW_SUFFIX}"
    )


class PowerPanel(QWidget):
    """One plot with its channel, band, view and y-limit choices."""

    y_limit_changed = Signal()

    def __init__(self, setting, channel_order, neighbors, limits_hz, view_hz, unit):
        """Build the panel.

        Args:
            setting: Dict with `channel`, `laplacian`, `band` `[low, high]` in Hz,
                `view` (`"time"` or `"frequency"`), `y_limits` (y limit per view
                and unit, as `YLimitBox` takes it); missing keys take the defaults of
                `_with_defaults`.
            channel_order: Electrode names in display order.
            neighbors: Electrode to the neighbors its Laplacian uses (empty: raw).
            limits_hz: `pipeline.filter_hz`, the band limits in time view.
            view_hz: `spectrum.view_hz`, the x range of frequency view.
            unit: `"db"` or `"uv2"`, the unit drawn first.
        """
        super().__init__()
        setting = _with_defaults(setting)
        # Kept as it is while there are no channels (a configuration error), so the
        # remembered choice is not lost.
        self._given = dict(setting)
        self._order = list(channel_order)
        self._view_hz = tuple(view_hz)
        self._spectrum_range = None
        # Qt does not hand Python tuples back as item data, so items hold an index.
        self._choices = [
            (name, laplacian) for laplacian in (False, True) for name in self._order
        ]
        self._channel = QComboBox()
        for name, laplacian in self._choices:
            self._channel.addItem(
                display_name(name, laplacian, len(neighbors.get(name, ())))
            )
        chosen = (setting["channel"], bool(setting["laplacian"]))
        if chosen in self._choices:
            self._channel.setCurrentIndex(self._choices.index(chosen))
        self._band = BandSpinBoxes(setting["band"], limits_hz)
        self._view = QComboBox()
        self._view.addItem("", TIME)
        self._view.addItem("", FREQUENCY)
        self._view.setCurrentIndex(max(self._view.findData(setting["view"]), 0))
        self._unit_key = unit
        self._y_limit = YLimitBox(setting["y_limits"], self.view, unit)
        self._y_limit.valueChanged.connect(self.y_limit_changed)
        self._unit = QLabel()
        self._overflow_text = QLabel()
        self._build_plot()
        self._lay_out()
        self._view.currentIndexChanged.connect(self._show_view_controls)
        self._show_view_controls()

    def _build_plot(self):
        self._plot = pg.PlotWidget()
        self._plot.setMouseEnabled(x=False, y=False)
        self._plot.setMenuEnabled(False)
        self._plot.hideButtons()
        self._plot.setMinimumHeight(PLOT_MIN_HEIGHT)
        self._curve = self._plot.plot()
        self._overflow = pg.ScatterPlotItem(size=OVERFLOW_SYMBOL_SIZE, pen=None)
        self._plot.addItem(self._overflow)
        self._overlays = PlotOverlays(self._plot.getPlotItem())

    def _lay_out(self):
        header = QHBoxLayout()
        for widget in (self._channel, self._view, self._band, self._y_limit):
            header.addWidget(widget)
        header.addStretch(1)
        header.addWidget(self._overflow_text)
        header.addWidget(self._unit)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(header)
        layout.addWidget(self._plot, 1)

    @property
    def channel(self):
        """`(electrode, laplacian)` of the chosen channel, e.g. `("C3", True)`."""
        return self._choices[self._channel.currentIndex()]

    def select_channel(self, channel, laplacian):
        """Choose a channel, e.g. `("C3", True)` for `C3 Lap-4`."""
        self._channel.setCurrentIndex(self._choices.index((channel, laplacian)))

    @property
    def view(self):
        """`"time"` or `"frequency"`."""
        return self._view.currentData()

    @property
    def spectrum_range(self):
        """`(low, high)` of the last spectrum drawn, in drawn units, or `None`."""
        return self._spectrum_range

    @property
    def fixed_y_range(self):
        """`(low, high)` of the fixed y range in the current view and unit, or
        `None` (automatic)."""
        return self._y_limit.fixed_range()

    def set_unit(self, unit):
        """Show the y limit of `unit` (`"db"` or `"uv2"`) in the current view."""
        self._unit_key = unit
        self._y_limit.set_mode(self.view, unit)

    def set_language(self, language):
        """Redraw the fixed texts in `language`."""
        self._view.setItemText(0, text(language, "view_time"))
        self._view.setItemText(1, text(language, "view_frequency"))
        self._y_limit.setSpecialValueText(text(language, "auto"))
        self._y_limit.setToolTip(text(language, "y_limit"))

    def setting(self):
        """The panel's choices, in the form `__init__` takes."""
        if not self._choices:
            return dict(self._given)
        channel, laplacian = self.channel
        return {
            "channel": channel,
            "laplacian": laplacian,
            "band": list(self._band.band()),
            "view": self.view,
            "y_limits": self._y_limit.limits(),
        }

    def refresh_time(self, session, span_s, latest, in_db):
        """Draw band power over the latest `span_s` seconds, with overlays; with a
        fixed y range, clip and mark the values beyond it (`in_db` must match the
        unit last given to `set_unit`)."""
        channel, laplacian = self.channel
        times, power_db = session.band_power_trace(
            channel, self._band.band(), span_s, laplacian
        )
        self._spectrum_range = None
        self._unit.setText(UNITS[(TIME, in_db)])
        self._curve.setPen(self._pen(channel))
        self._draw(
            times - latest, power_db if in_db else db_to_power(power_db), channel
        )
        self._overlays.set_markers(
            [(t - latest, "") for t, _ in session.markers(span_s)]
        )
        self._overlays.set_shading(_shading(session, span_s, latest, channel))
        self._plot.setXRange(-span_s, 0, padding=0)
        if self.fixed_y_range is None:
            self._plot.enableAutoRange(axis="y")

    def refresh_frequency(self, session, in_db):
        """Draw the channel's mean spectrum over `view_hz`; with a fixed y range,
        clip and mark the values beyond it (`in_db` must match the unit last given
        to `set_unit`)."""
        channel, laplacian = self.channel
        frequencies, psd = session.spectrum(channel, laplacian)
        self._unit.setText(UNITS[(FREQUENCY, in_db)])
        self._overlays.set_markers([])
        self._overlays.set_shading([])
        self._plot.setXRange(*self._view_hz, padding=0)
        # Only the shown range sets the y range: the high power below 3 Hz would
        # otherwise squash the part of interest.
        shown = (frequencies >= self._view_hz[0]) & (frequencies <= self._view_hz[1])
        values = _to_unit(psd[shown], in_db)
        self._curve.setPen(self._pen(channel))
        finite = values[np.isfinite(values)]
        self._spectrum_range = (
            (float(finite.min()), float(finite.max())) if finite.size else None
        )
        self._draw(frequencies[shown], values, channel)

    def _draw(self, x, values, channel):
        """Draw the trace; with a fixed y range, fix it and clip and mark."""
        y_limits = self.fixed_y_range
        if y_limits is None:
            self._curve.setData(x, values)
            self._clear_overflow()
        else:
            self._draw_clipped(x, values, y_limits, channel)
            self.set_y_range(*y_limits)

    def _draw_clipped(self, x, values, y_limits, channel):
        """Draw `values` clipped to `y_limits`, with a triangle on the edge at each
        point beyond it and the true extreme in the header."""
        low, high = y_limits
        self._curve.setData(x, np.clip(values, low, high))
        above, below = values > high, values < low
        n_above, n_below = int(above.sum()), int(below.sum())
        self._overflow.setData(
            x=np.concatenate([x[above], x[below]]),
            y=np.concatenate([np.full(n_above, high), np.full(n_below, low)]),
            symbol=[ABOVE_SYMBOL] * n_above + [BELOW_SYMBOL] * n_below,
            brush=channel_color(channel, self._order),
        )
        self._overflow_text.setText(_overflow_text(values, above, below))

    def _clear_overflow(self):
        self._overflow.setData(x=[], y=[])
        self._overflow_text.setText("")

    def set_y_range(self, low, high):
        """Fix the y range."""
        self._plot.setYRange(low, high, padding=Y_PADDING)

    def _pen(self, channel):
        return pg.mkPen(channel_color(channel, self._order), width=TRACE_WIDTH)

    def _show_view_controls(self):
        """The band applies to time view only; the y limit follows the view."""
        self._band.setEnabled(self.view == TIME)
        self._y_limit.set_mode(self.view, self._unit_key)
        self.y_limit_changed.emit()


class PowerView(QWidget):
    """Header with the unit choice, then the power panels in a grid.

    Panels in frequency view redraw every `spectrum_every` draws: their spectrum
    averages 2 s of frames, so it changes slowly.
    """

    def __init__(
        self,
        session,
        panels,
        channel_order,
        limits_hz,
        view_hz,
        unit,
        language,
        spectrum_every,
    ):
        """Build the header and panels.

        Args:
            session: The `MonitorSession` to draw.
            panels: Panel settings, as `PowerPanel` takes them.
            channel_order: Electrode names in display order.
            limits_hz: `pipeline.filter_hz`, the band limits in time view.
            view_hz: `spectrum.view_hz`, the x range of frequency view.
            unit: `"db"` or `"uv2"`.
            language: Interface language key.
            spectrum_every: Frequency panels redraw every this many draws.
        """
        super().__init__()
        self._session = session
        self._spectrum_every = spectrum_every
        self._draws = 0
        self._title = QLabel()
        self._unit_label = QLabel()
        self._unit = QComboBox()
        self._unit.addItem("", "db")
        self._unit.addItem("", "uv2")
        self._unit.setCurrentIndex(max(self._unit.findData(unit), 0))
        self._panels = [
            PowerPanel(
                setting,
                channel_order,
                session.laplacian_neighbors,
                limits_hz,
                view_hz,
                self.unit,
            )
            for setting in panels
        ]
        for panel in self._panels:
            panel.y_limit_changed.connect(self._redraw_spectra)
        self._unit.currentIndexChanged.connect(self._set_panel_units)
        header = QHBoxLayout()
        header.addWidget(self._title)
        header.addStretch(1)
        header.addWidget(self._unit_label)
        header.addWidget(self._unit)
        grid = QGridLayout()
        for index, panel in enumerate(self._panels):
            grid.addWidget(panel, index // GRID_COLUMNS, index % GRID_COLUMNS)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(header)
        layout.addLayout(grid, 1)
        self.set_language(language)

    @property
    def unit(self):
        """`"db"` or `"uv2"` (linear)."""
        return self._unit.currentData()

    def set_language(self, language):
        """Redraw the fixed texts in `language`."""
        self._title.setText(f"<b>{text(language, 'power')}</b>")
        self._unit_label.setText(text(language, "unit"))
        self._unit.setItemText(0, text(language, "unit_db"))
        self._unit.setItemText(1, text(language, "unit_linear"))
        for panel in self._panels:
            panel.set_language(language)

    def settings(self):
        """Choices to remember between sessions."""
        return {
            "unit": self.unit,
            "power_panels": [panel.setting() for panel in self._panels],
        }

    def refresh(self, span_s):
        """Redraw time-view panels every call, frequency-view panels less often."""
        latest = self._session.status.latest_time
        if latest is None:
            return
        in_db = self.unit == "db"
        spectra_due = self._draws % self._spectrum_every == 0
        self._draws += 1
        for panel in self._panels:
            if panel.view == TIME:
                panel.refresh_time(self._session, span_s, latest, in_db)
            elif spectra_due:
                panel.refresh_frequency(self._session, in_db)
        if spectra_due:
            self._share_spectrum_range()

    def _set_panel_units(self):
        for panel in self._panels:
            panel.set_unit(self.unit)
        self._redraw_spectra()

    def _redraw_spectra(self):
        self._draws = 0  # the spectra redraw at the next draw

    def _share_spectrum_range(self):
        """Give the automatic frequency-view panels one y range, so none of them is
        rescaled against another; panels with a fixed range keep their own."""
        auto = [
            panel
            for panel in self._panels
            if panel.view == FREQUENCY and panel.fixed_y_range is None
        ]
        ranges = [p.spectrum_range for p in auto if p.spectrum_range is not None]
        if not ranges:
            return
        low = min(r[0] for r in ranges)
        high = max(r[1] for r in ranges)
        for panel in auto:
            panel.set_y_range(low, high)


def _with_defaults(setting):
    """Fill a panel setting's missing keys: normal channel, time view."""
    defaults = {"laplacian": False, "view": TIME, "y_limits": {}}
    return defaults | dict(setting)


def _to_unit(power, in_db):
    """Power density in µV²/Hz to the drawn unit: dB re 1 µV²/Hz or unchanged."""
    if not in_db:
        return power
    with np.errstate(divide="ignore", invalid="ignore"):
        return DB_PER_DECADE * np.log10(power)


def _overflow_text(values, above, below):
    """Header note of a clipped spectrum: the true maximum and/or minimum, e.g.
    `▲ 42.1`; empty when nothing is beyond the range."""
    parts = []
    if above.any():
        parts.append(f"{ABOVE_MARK} {values[above].max():.1f}")
    if below.any():
        parts.append(f"{BELOW_MARK} {values[below].min():.1f}")
    return "  ".join(parts)


def _shading(session, span_s, latest, channel):
    """Issue rectangles of `channel` and of the stream over the latest `span_s`."""
    return [
        (
            max(s.start, latest - span_s) - latest,
            (latest if s.end is None else s.end) - latest,
            -SHADING_LIMIT,
            SHADING_LIMIT,
            s.severity,
        )
        for s in session.issue_spans(span_s)
        if s.target in (channel, "stream")
    ]
