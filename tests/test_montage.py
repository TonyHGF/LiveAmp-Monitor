"""the cap file, the grid neighbors, and the Laplacian per electrode."""

import numpy as np

from analysis.preprocessing.laplacian import laplacian, laplacian_neighbors
from conftest import LAYOUT_16
from tools.cap_check import check_cap, check_references, check_stream_labels
from tools.ten_ten import ALL_NAMES, adjacent_pairs, head_position

CAP_FILE, PICKER = "montage.yaml", "LiveAmp-Monitor.exe"


def test_cap_file_is_the_16_channel_layout_and_passes(cap):
    assert tuple(cap["electrodes"].values()) == LAYOUT_16
    assert check_cap(cap, CAP_FILE, PICKER) == []


def test_laplacian_neighbor_counts_of_the_16_channel_layout():
    # direct neighbors only, n >= 2 or raw.
    neighbors = laplacian_neighbors(LAYOUT_16, min_neighbors=2)
    counts = {name: len(found) for name, found in neighbors.items()}
    assert {n for n, c in counts.items() if c == 4} == {"C3", "Cz", "C4"}
    assert {n for n, c in counts.items() if c == 2} == {"C1", "C2", "CP3", "CP4"}
    raw = {"Fpz", "FC3", "FCz", "FC4", "C5", "C6", "CPz", "P3", "P4"}
    assert {n for n, c in counts.items() if c == 0} == raw
    assert set(neighbors["C3"]) == {"FC3", "CP3", "C5", "C1"}
    assert set(neighbors["C1"]) == {"C3", "Cz"}  # left and right
    assert set(neighbors["CP3"]) == {"C3", "P3"}  # front and back


def test_laplacian_subtracts_neighbor_mean_and_passes_raw_channels_through():
    names = list(LAYOUT_16)
    neighbors = laplacian_neighbors(names, min_neighbors=2)
    rng = np.random.default_rng(0)
    samples = rng.normal(0, 20, (len(names), 100))
    original = samples.copy()
    out = laplacian(samples, names, neighbors)
    row = {name: i for i, name in enumerate(names)}
    expected_c3 = samples[row["C3"]] - np.mean(
        [samples[row[n]] for n in ("FC3", "CP3", "C5", "C1")], axis=0
    )
    np.testing.assert_allclose(out[row["C3"]], expected_c3)
    np.testing.assert_array_equal(out[row["Fpz"]], samples[row["Fpz"]])
    np.testing.assert_array_equal(samples, original)


def test_any_layout_gets_neighbors_without_error():
    for layout in (["Fpz"], ["Fp1", "O2", "Iz"], list(ALL_NAMES)):
        neighbors = laplacian_neighbors(layout, min_neighbors=2)
        assert set(neighbors) == set(layout)


def test_gel_bridge_pairs_touch_on_the_grid_diagonals_included():
    pairs = {frozenset(p) for p in adjacent_pairs(LAYOUT_16)}
    assert frozenset(("C3", "C1")) in pairs
    assert frozenset(("C1", "FC3")) in pairs  # diagonal
    assert frozenset(("C3", "Cz")) not in pairs  # two columns apart
    assert frozenset(("Fpz", "FCz")) not in pairs


def test_misspelled_name_is_a_configuration_error_naming_the_fix(cap):
    cap = dict(cap)
    cap["electrodes"] = dict(cap["electrodes"], **{"EEG 1_3": "FCZ"})
    cap.pop("positions")
    problems = check_cap(cap, CAP_FILE, PICKER)
    assert len(problems) == 1
    assert "'FCZ'" in problems[0].found and "'FCz'" in problems[0].found
    assert PICKER in problems[0].fix


def test_positions_that_disagree_with_the_table_are_a_configuration_error(cap):
    cap = dict(cap)
    cap["positions"] = dict(cap["positions"], C3=[-0.5, 0.0])
    problems = check_cap(cap, CAP_FILE, PICKER)
    assert len(problems) == 1 and "C3" in problems[0].found


def test_cap_positions_equal_the_ten_ten_table(cap):
    for name, position in cap["positions"].items():
        np.testing.assert_allclose(position, head_position(name), atol=1e-3)


def test_settings_naming_electrodes_off_the_cap_are_a_configuration_error():
    references = {"session.yaml display.power_panels": ["C3", "O1"]}
    problems = check_references(list(LAYOUT_16), references, CAP_FILE, PICKER)
    assert len(problems) == 1 and "O1" in problems[0].found


def test_stream_labels_must_equal_cap_labels_exactly(cap):
    electrodes = cap["electrodes"]
    labels = list(electrodes)
    assert check_stream_labels("s", labels, electrodes, [], CAP_FILE, PICKER) == []
    # A 32-channel stream with the 16-channel cap file: extra labels, nothing dropped.
    more = labels + [f"EEG 1_{n}" for n in range(17, 33)]
    problems = check_stream_labels("s", more, electrodes, [], CAP_FILE, PICKER)
    assert len(problems) == 1 and "EEG 1_17" in problems[0].found
    assert "ignored" in problems[0].fix
    # Listed as ignored, the same stream is accepted.
    ignored = more[16:]
    assert check_stream_labels("s", more, electrodes, ignored, CAP_FILE, PICKER) == []
    # A missing label.
    problems = check_stream_labels("s", labels[:-1], electrodes, [], CAP_FILE, PICKER)
    assert len(problems) == 1 and labels[-1] in problems[0].found
    assert problems[0].lines()[0].startswith("Configuration error:")
