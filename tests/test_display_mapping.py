"""topomaps over the whole 10-10 head, and channel colors by position."""

import colorsys

import numpy as np

from analysis.topomap import head_values, topomap_grid
from conftest import LAYOUT_16
from online.display.monitor.colors import ERROR_COLOR, WARNING_COLOR, channel_color
from tools.ten_ten import ALL_NAMES, head_position, mirror_name, scalp_order

HUE_TOLERANCE_DEG = 25  # how close to an issue color's hue a channel may come


def _hls(hex_color):
    rgb = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    return colorsys.rgb_to_hls(*rgb)


def test_positions_without_a_value_are_zero_db():
    values = np.arange(1.0, len(LAYOUT_16) + 1)
    on_head = head_values(values, LAYOUT_16)
    by_name = dict(zip(ALL_NAMES, on_head))
    assert by_name["C3"] == values[LAYOUT_16.index("C3")]
    assert by_name["O1"] == 0.0
    assert np.count_nonzero(on_head) == len(LAYOUT_16)


def test_whole_head_map_passes_through_the_shown_electrodes():
    values = np.zeros(len(LAYOUT_16))
    values[LAYOUT_16.index("C3")] = -6.0
    head = {name: head_position(name) for name in ALL_NAMES}
    grid = topomap_grid(head_values(values, LAYOUT_16), ALL_NAMES, head, 201)
    x, y = head_position("C3")
    column, row = round((x + 1) * 100), round((y + 1) * 100)
    assert abs(grid[row, column] - (-6.0)) < 0.5


def test_colors_are_distinct_mirrored_and_never_issue_colors():
    colors = {name: channel_color(name, LAYOUT_16) for name in LAYOUT_16}
    assert len(set(colors.values())) == len(LAYOUT_16)
    issue_hues = [_hls(c)[0] * 360 for c in (ERROR_COLOR, WARNING_COLOR)]
    for name, color in colors.items():
        hue, lightness, saturation = _hls(color)
        mirror = mirror_name(name)
        if mirror != name and mirror in colors:
            assert abs(_hls(colors[mirror])[1] - lightness) < 0.01  # same lightness
            assert colors[mirror] != color
        if saturation > 0.1:
            for issue in issue_hues:
                distance = min(abs(hue * 360 - issue), 360 - abs(hue * 360 - issue))
                assert distance > HUE_TOLERANCE_DEG, (name, color)


def test_scalp_order_is_front_to_back_then_left_to_right():
    order = scalp_order(LAYOUT_16)
    assert order[:4] == ["Fpz", "FC3", "FCz", "FC4"]
    assert order[4:11] == ["C5", "C3", "C1", "Cz", "C2", "C4", "C6"]
