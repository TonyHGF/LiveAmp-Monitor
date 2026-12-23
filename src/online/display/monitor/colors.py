"""Colors of the monitor: one fixed color per channel, and reserved issue colors."""

import colorsys
from functools import lru_cache

from tools.ten_ten import grid_position

# Channel colors come from each electrode's place on the 10-10 grid. Mirror
# pairs (C3 and C4) share lightness; their hues mirror around blue, left toward green
# and right toward purple. Midline electrodes are neutral. Red, orange and yellow are
# left out so they only ever mean an issue.
MIRROR_HUE_DEG = 210.0  # blue
HUE_OFFSET_DEG = (20.0, 110.0)  # nearest and farthest pair from blue: 100° to 320°
LATERAL_LIGHTNESS = (0.36, 0.52)  # alternated between neighboring pairs
LATERAL_SATURATION = 0.65
MIDLINE_LIGHTNESS = (0.15, 0.55)  # front electrode darkest
SINGLE_PAIR_OFFSET = 0.5  # with one pair, place it halfway along HUE_OFFSET_DEG

ERROR_COLOR = "#D93F3E"
WARNING_COLOR = "#C98A12"
ERROR_FILL = (226, 75, 74, 45)  # RGBA, light enough to see the trace on top
WARNING_FILL = (239, 159, 39, 45)
MARKER_COLOR = "#3C3489"
MIDLINE_GREY = "#5F5E5A"
OK_COLOR = "#2E7D32"
# Diverging color maps for the two topomaps, low / zero / high. Map A uses the usual
# ERD colors (blue = power dropped); map B differs on purpose so the two are not
# confused.
SELF_MAP_COLORS = ("#2166AC", "#F7F7F7", "#B2182B")  # blue, white, red
CHANNEL_MAP_COLORS = ("#762A83", "#F7F7F7", "#1B7837")  # purple, white, green


def channel_color(name, channel_names):
    """Return the fixed color of electrode `name` on a cap with `channel_names`.

    The color depends on the cap's electrodes, so that its colors spread over the
    allowed hues; the same cap always gives the same colors. A name not on the cap
    is grey.
    """
    return _cap_colors(tuple(channel_names)).get(name, MIDLINE_GREY)


@lru_cache(maxsize=8)
def _cap_colors(channel_names):
    """Hex color per electrode of the cap, as described at the top of this module."""
    positions = {name: grid_position(name) for name in channel_names}
    # One slot per mirror pair (row, |column|), front to back, then medial to lateral.
    pairs = sorted(
        {(row, abs(col)) for row, col in positions.values() if col},
        key=lambda pair: (-pair[0], pair[1]),
    )
    midline = sorted((row for row, col in positions.values() if not col), reverse=True)
    colors = {}
    for name, (row, col) in positions.items():
        if col:
            slot = pairs.index((row, abs(col)))
            colors[name] = _lateral(slot, len(pairs), left=col < 0)
        else:
            colors[name] = _grey(midline.index(row), len(midline))
    return colors


def _lateral(slot, n_slots, left):
    """Color of mirror-pair slot `slot` of `n_slots` on the left or right side."""
    fraction = slot / (n_slots - 1) if n_slots > 1 else SINGLE_PAIR_OFFSET
    offset = HUE_OFFSET_DEG[0] + fraction * (HUE_OFFSET_DEG[1] - HUE_OFFSET_DEG[0])
    hue = MIRROR_HUE_DEG - offset if left else MIRROR_HUE_DEG + offset
    lightness = LATERAL_LIGHTNESS[slot % len(LATERAL_LIGHTNESS)]
    return _hex(colorsys.hls_to_rgb(hue / 360.0, lightness, LATERAL_SATURATION))


def _grey(index, count):
    """Neutral color `index` of `count` midline electrodes, darkest at the front."""
    low, high = MIDLINE_LIGHTNESS
    level = low + (high - low) * (index / (count - 1) if count > 1 else 0)
    return _hex((level, level, level))


def _hex(rgb):
    return "#" + "".join(f"{round(channel * 255):02X}" for channel in rgb)


def issue_color(severity):
    """Text color for an issue of severity `"error"` or `"warning"`."""
    return ERROR_COLOR if severity == "error" else WARNING_COLOR


def issue_fill(severity):
    """Background fill (RGBA) for an issue of severity `"error"` or `"warning"`."""
    return ERROR_FILL if severity == "error" else WARNING_FILL
