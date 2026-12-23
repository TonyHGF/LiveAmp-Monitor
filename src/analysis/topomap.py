"""Per-channel values for the monitor's topomaps, and their interpolation over the head.

Both reference functions
divide by a median, so a few bursts or one bad channel barely move the reference.
"""

import numpy as np
from scipy.interpolate import RBFInterpolator

from tools.ten_ten import ALL_NAMES
from tools.units import DB_PER_DECADE

HEAD_RADIUS = 1.0
MIN_ELECTRODES = 3


def topomap_grid(values, channel_names, montage, resolution):
    """Spread per-channel values over a square grid covering the head.

    Stateless. Called by the monitor's topomap view on band power that the session
    has already averaged, so the view itself computes nothing. Thin-plate spline
    interpolation passes exactly through each electrode's value.

    Args:
        values: One value per channel, shape `(C,)`, in any unit (e.g. dB re 1 µV²).
        channel_names: Channel names, length `C`, in the order of `values`.
        montage: Electrode name to `(x, y)` head coordinates: unit circle, nose at
            `(0, 1)`. Must cover every name in `channel_names`.
        resolution: Grid points along each side; at least 2.

    Returns:
        Grid of shape `(resolution, resolution)` in the unit of `values`, indexed
        `[row, column]` = `[y, x]` with y and x running from -1 to 1. Points outside
        the head circle are NaN.
    """
    values = np.asarray(values, dtype=float)
    if values.ndim != 1 or len(values) != len(channel_names):
        raise ValueError(
            f"Expected `values` of shape ({len(channel_names)},), received {values.shape}."
        )
    if len(values) < MIN_ELECTRODES:
        raise ValueError(
            f"Expected at least {MIN_ELECTRODES} channels, received {len(values)}."
        )
    if missing := [name for name in channel_names if name not in montage]:
        raise ValueError(f"Expected `montage` to contain {missing}.")
    if resolution < 2:
        raise ValueError(f"Expected `resolution` >= 2, received {resolution}.")

    points = np.array([montage[name] for name in channel_names], dtype=float)
    spline = RBFInterpolator(points, values, kernel="thin_plate_spline")
    axis = np.linspace(-HEAD_RADIUS, HEAD_RADIUS, resolution)
    x, y = np.meshgrid(axis, axis)
    grid = spline(np.column_stack([x.ravel(), y.ravel()])).reshape(x.shape)
    grid[x**2 + y**2 > HEAD_RADIUS**2] = np.nan
    return grid


def head_values(values, channel_names):
    """Place per-channel dB values on every 10-10 position, 0 dB where none is shown.

    Stateless. Called by the monitor's topomap view before `topomap_grid`, so every
    layout is drawn over the same whole head. 0 dB is the middle of both
    maps' color scales, so a position without a value draws as neutral.

    Args:
        values: One value per channel, shape `(C,)`, in dB; NaN counts as not shown.
        channel_names: 10-10 names, length `C`, in the order of `values`.

    Returns:
        Values in dB, shape `(len(ALL_NAMES),)`, in the order of `ten_ten.ALL_NAMES`.
    """
    values = np.asarray(values, dtype=float)
    if values.ndim != 1 or len(values) != len(channel_names):
        raise ValueError(
            f"Expected `values` of shape ({len(channel_names)},), received {values.shape}."
        )
    if unknown := [name for name in channel_names if name not in ALL_NAMES]:
        raise ValueError(f"Expected 10-10 names, received {unknown}.")
    shown = dict(zip(channel_names, np.nan_to_num(values, nan=0.0)))
    return np.array([shown.get(name, 0.0) for name in ALL_NAMES])


def self_relative_db(now, past):
    """Map A: each channel's band power now, relative to its own recent past.

    Stateless and causal: `past` holds only frames before those in `now`. Medians on
    both sides, so a channel whose power does not change shows about 0 dB: frame
    power is right-skewed, and a mean against a median would sit above 0 dB. Called
    by the monitor's topomap view with band power from `MonitorSession`.

    Args:
        now: Band power of the frames in the "now" span, shape `(M, C)` with M >= 1,
            in µV², positive.
        past: Band power of the frames in the reference span before it, shape
            `(N, C)` with N >= 1, in µV², positive, same channel order.

    Returns:
        `10 * log10(median(now) / median(past))` per channel, medians over frames,
        shape `(C,)`, in dB.
    """
    now = _frames(now, "now")
    past = _frames(past, "past")
    if past.shape[1] != now.shape[1]:
        raise ValueError(
            f"Expected `past` with {now.shape[1]} channels like `now`, "
            f"received shape {past.shape}."
        )
    return DB_PER_DECADE * np.log10(np.median(now, axis=0) / np.median(past, axis=0))


def channel_relative_db(now):
    """Map B: each channel's band power relative to the median channel.

    Stateless. Called by the monitor's topomap view with band power from
    `MonitorSession`.

    Args:
        now: Band power of the frames in the "now" span, shape `(M, C)` with M >= 1
            and C >= 1, in µV², positive.

    Returns:
        `10 * log10(m / median over channels of m)` per channel, where `m` is each
        channel's median over frames, shape `(C,)`, in dB.
    """
    level = np.median(_frames(now, "now"), axis=0)
    return DB_PER_DECADE * np.log10(level / np.median(level))


def _frames(values, name):
    """Check band power frames `(frames, channels)`, both non-empty; return as floats."""
    values = _positive_power(values, name, ndim=2)
    if 0 in values.shape:
        raise ValueError(
            f"Expected `{name}` with at least one frame and one channel, "
            f"received shape {values.shape}."
        )
    return values


def _positive_power(values, name, ndim):
    """Return `values` as a float array after checking its rank and that it is > 0."""
    values = np.asarray(values, dtype=float)
    if values.ndim != ndim:
        raise ValueError(
            f"Expected `{name}` with {ndim} dimension(s), received shape {values.shape}."
        )
    if not np.all(np.isfinite(values)) or np.any(values <= 0):
        raise ValueError(
            f"Expected `{name}` to be finite power > 0 µV², "
            f"received min {np.min(values) if values.size else 'none'}."
        )
    return values
