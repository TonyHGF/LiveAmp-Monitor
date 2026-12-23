"""Synthetic checks for the raw file set and event-to-sample alignment."""

import csv
from configparser import ConfigParser

import numpy as np
import pytest

from online.recording import Recording


@pytest.fixture
def recording(tmp_path):
    rec = Recording(tmp_path, ("C4", "C3"), 250, 4.0, stream_name="Test")
    yield rec
    rec.close()


def events(rec):
    with rec.path.with_suffix(".csv").open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def markers(rec):
    text = rec.path.with_suffix(".vmrk").read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.startswith("Mk")]


def test_raw_file_order_precision_start_boundary_and_header(recording):
    rec = recording
    rec.add_samples([], [])
    rec.add_samples([[0, 0]], [3.0])
    rec.add_samples([[0, 0], [64, -3], [300, 8]], [3.996, 4, 4.004])
    rec.add_samples([[200, 100]], [4.008])
    assert rec.sample_count == 3
    assert rec.marker_count == rec.unmatched_count == 0
    assert rec.folder == rec.path.parent
    assert {p.suffix for p in rec.folder.iterdir()} == {
        ".eeg",
        ".vhdr",
        ".vmrk",
        ".csv",
        ".timestamps",
    }
    # Read while recording, without requiring close() to flush the last chunk.
    header = ConfigParser(interpolation=None)
    header.read_string(rec.path.read_text(encoding="utf-8").split("\n", 1)[1])
    info = header["Common Infos"]
    assert info["DataOrientation"] == "MULTIPLEXED"
    assert info["NumberOfChannels"] == "2"
    assert float(info["SamplingInterval"]) == 4000
    assert info["MarkerFile"] == rec.path.with_suffix(".vmrk").name
    assert header["Binary Infos"]["BinaryFormat"] == "IEEE_FLOAT_32"
    assert list(header["Channel Infos"].values()) == ["C4,,1,µV", "C3,,1,µV"]
    raw = np.fromfile(rec.folder / info["DataFile"], "<f4")
    np.testing.assert_array_equal(raw, [64, -3, 300, 8, 200, 100])
    times = np.fromfile(rec.path.with_suffix(".timestamps"), "<f8")
    np.testing.assert_array_equal(times, [4, 4.004, 4.008])


def test_markers_keep_keypress_time_and_align_after_delivery(recording):
    rec = recording
    t = 4.002000123456789
    wall = "2026-01-01T12:00:01.123456+08:00"
    rec.add_marker(t, '左手, "开始"', wall)
    (row,) = events(rec)
    assert row["status"] == "pending" and row["eeg_sample_position"] == ""
    assert float(row["lsl_time"]) == t and row["wall_time"] == wall
    assert row["description"] == '左手, "开始"' and row["source"] == "manual"
    assert rec.marker_count == rec.unmatched_count == 1
    rec.add_samples([[0, 0]], [4.0])
    assert markers(rec) == ["Mk1=New Segment,,1,1,0"]
    rec.add_samples([[0, 0], [1, 2]], [4.004, 4.008])
    (aligned,) = events(rec)
    assert aligned == dict(
        row,
        status="aligned",
        eeg_sample_position="2",
        sample_lsl_time="4.004",
        sample_delay_ms=str((4.004 - t) * 1000),
    )
    assert markers(rec)[1] == r'Mk2=Comment,左手\1 "开始",2,1,0'
    assert rec.unmatched_count == 0


def test_delayed_events_order_duplicates_gaps_and_late_boundaries(recording):
    rec = recording
    rec.add_marker(3.999, "pre-start", "old", "external")
    rec.add_marker(4.04, "11", "a", "external")
    rec.add_marker(6, "after recording", "b")
    rec.add_samples(np.ones((3, 2)), [4.001, 4.005, 5.0])
    rec.add_marker(4.005, "S 21", "c")
    rec.add_marker(4.005, "另一条", "d")
    rec.add_marker(4, "Start", "e")
    rec.add_marker(5, "End", "f")
    rec.close()
    rec.close()
    rows = events(rec)
    assert rec.marker_count == 6 and rec.unmatched_count == 1
    assert [r["wall_time"] for r in rows] == list("ecdafb")
    assert [r["eeg_sample_position"] for r in rows] == ["1", "2", "2", "3", "3", ""]
    assert [r["code"] for r in rows] == ["", "21", "", "11", "", ""]
    assert rows[3]["source"] == "external"
    assert (
        rows[-1]["status"] == "unmatched"
        and rows[-1]["description"] == "after recording"
    )
    assert markers(rec) == [
        "Mk1=New Segment,,1,1,0",
        "Mk2=Comment,Start,1,1,0",
        "Mk3=Stimulus,S 21,2,1,0",
        "Mk4=Comment,另一条,2,1,0",
        "Mk5=Stimulus,S 11,3,1,0",
        "Mk6=Comment,End,3,1,0",
    ]


def test_multiple_pending_events_resolve_over_successive_chunks(recording):
    rec = recording
    for i in [4, 7, 6, 5]:
        rec.add_marker(i, f"mark {i}", f"wall {i}")
    for i in [4, 5, 6, 7]:
        rec.add_samples([[i, i]], [i])
        assert rec.unmatched_count == 7 - i
        assert [row["status"] for row in events(rec)] == ["aligned"] * (i - 3) + [
            "pending"
        ] * (7 - i)
    assert [row["eeg_sample_position"] for row in events(rec)] == ["1", "2", "3", "4"]
    assert len(markers(rec)) == 5


def test_no_samples_does_not_fabricate_an_event_position(recording):
    rec = recording
    rec.add_marker(4.01, "text", "time")
    rec.close()
    assert rec.sample_count == 0 and rec.unmatched_count == 1
    assert events(rec)[0]["status"] == "unmatched"
    assert events(rec)[0]["eeg_sample_position"] == ""
    assert markers(rec) == ["Mk1=New Segment,,1,1,0"]
    with pytest.raises(RuntimeError):
        rec.add_samples([[1, 2]], [4.01])
    with pytest.raises(RuntimeError):
        rec.add_marker(4.01, "later", "time")


@pytest.mark.parametrize(
    "times", [[4.001, 4.0], [4, 4.004], [4.01, 4.01], [4.001, np.nan]]
)
def test_bad_chunks_leave_the_previous_complete_files_intact(recording, times):
    rec = recording
    rec.add_samples([[1, 2]], [4])
    with pytest.raises(ValueError):
        rec.add_samples(np.ones((2, 2)), times)
    with pytest.raises(ValueError):
        rec.add_samples([[1, 2, 3]], [4.008])
    with pytest.raises(ValueError):
        rec.add_samples([[np.inf, 1]], [4.008])
    assert rec.sample_count == 1
    assert rec.path.with_suffix(".eeg").stat().st_size == 8
    assert rec.path.with_suffix(".timestamps").stat().st_size == 8


def test_unique_sessions_and_simulated_file_names(tmp_path):
    sessions = [
        Recording(tmp_path, ("Cz",), 500, 1, simulated=demo)
        for demo in (True, True, False)
    ]
    assert len({rec.folder for rec in sessions}) == 3
    for rec in sessions:
        rec.close()
        demo = rec is not sessions[-1]
        assert rec.folder.name.startswith("SIMULATED_") == demo
        assert all(p.stem == rec.folder.name for p in rec.folder.iterdir())
        assert ("SIMULATED" in rec.path.read_text(encoding="utf-8")) == demo
