"""Exercise LSL channel mapping and connection errors without hardware or a network."""

from unittest.mock import Mock

import numpy as np
import pylsl
import pytest
from pylsl.util import LostError, TimeoutError as LSLTimeoutError

from online.lsl.eeg_input import open_eeg, pull_eeg
from online.lsl.marker_input import open_marker_inlet, visible_markers
from tools.cap_check import CapMismatch


@pytest.fixture
def source(monkeypatch):
    """Use genuine LSL metadata and a local stand-in for the transport."""
    info = pylsl.StreamInfo("Test", "EEG", 3, 250, pylsl.cf_float32)
    info.set_channel_labels(["B", "ACC", "A"])
    info.set_channel_units(["mV", "mg", "V"])
    inlet = Mock(channel_count=3)
    inlet.info.return_value = info
    monkeypatch.setattr(pylsl, "resolve_streams", Mock(return_value=[info]))
    monkeypatch.setattr(pylsl, "StreamInlet", Mock(return_value=inlet))
    return info, inlet


def _open():
    cap = {
        "stream_name": "Test",
        "electrodes": {"A": "C3", "B": "C4"},
        "ignored": ["ACC"],
    }
    return open_eeg(cap, 0.5, "montage.yaml", "Monitor")


def test_stream_order_is_mapped_and_units_are_per_channel(source):
    info, inlet = source
    stream = _open()
    pylsl.StreamInlet.assert_called_once_with(
        info, processing_flags=pylsl.proc_clocksync | pylsl.proc_dejitter
    )
    inlet.info.assert_called_once_with(timeout=0.5)
    assert stream.channel_names == ("C3", "C4")
    assert stream.sampling_rate == 250
    inlet.pull_chunk.return_value = (
        [[0.002, 54, 4e-6], [-0.003, 50, 2e-6]],
        [1, 1.004],
    )
    samples, times = pull_eeg(stream)
    np.testing.assert_allclose(samples, [[4, 2], [2, -3]])
    np.testing.assert_array_equal(times, [1, 1.004])
    inlet.pull_chunk.return_value = ([], [])
    assert pull_eeg(stream)[0].shape == (0, 2)


@pytest.mark.parametrize("unit", ["µV", "μV", "uV", " microvolts "])
def test_microvolt_spellings(source, unit):
    info, _ = source
    info.set_channel_units([unit, "mg", unit])
    np.testing.assert_array_equal(_open().microvolts_per_unit, [1, 1])


@pytest.mark.parametrize("unit", ["", "mg", "unknown"])
def test_unknown_eeg_units_are_not_guessed(source, unit):
    info, _ = source
    info.set_channel_units([unit, "mg", "uV"])
    with pytest.raises(ValueError, match="units"):
        _open()


@pytest.mark.parametrize("label", ["A", ""])
def test_duplicate_or_blank_channel_label_blocks_processing(source, label):
    info, _ = source
    info.set_channel_labels(["B", label, "A"])
    with pytest.raises(CapMismatch, match="duplicate|unlabeled"):
        _open()


def test_duplicate_labels_are_rejected_even_if_all_expected_inputs_are_present(source):
    info, _ = source
    info.set_channel_labels(["B", "A", "A"])
    cap = {"stream_name": "Test", "electrodes": {"A": "C3", "B": "C4"}}
    with pytest.raises(CapMismatch, match="duplicate"):
        open_eeg(cap, 0.5, "montage.yaml", "Monitor")


@pytest.mark.parametrize("field", ["labels", "units"])
def test_incomplete_channel_metadata_does_not_crash_or_guess(source, field):
    info, inlet = source
    metadata = Mock(wraps=info)
    getattr(metadata, "get_channel_" + field).return_value = ["A"]
    inlet.info.return_value = metadata
    with pytest.raises(ValueError, match=field):
        _open()


@pytest.mark.parametrize("count", [0, 2])
def test_exact_unique_stream_name_without_logging_other_sources(source, count):
    info, _ = source
    unrelated = pylsl.StreamInfo("Unrelated", "EEG", 1, 250)
    pylsl.resolve_streams.return_value = [info] * count + [unrelated]
    with pytest.raises(ValueError, match=f"received {count}") as exc:
        _open()
    assert "Unrelated" not in str(exc.value)
    pylsl.StreamInlet.assert_not_called()


@pytest.mark.parametrize("rate", [0, 80, 100, float("nan"), float("inf")])
def test_incompatible_sampling_rates_are_rejected_before_processing(source, rate):
    info = Mock()
    info.name.return_value = "Test"
    info.channel_format.return_value = pylsl.cf_float32
    info.nominal_srate.return_value = rate
    pylsl.resolve_streams.return_value = [info]
    with pytest.raises(ValueError, match="sampling rate"):
        _open()
    pylsl.StreamInlet.assert_not_called()


def test_marker_stream_cannot_be_used_as_eeg(source):
    marker = pylsl.StreamInfo("Test", "Markers", 1, 0, pylsl.cf_string)
    pylsl.resolve_streams.return_value = [marker]
    with pytest.raises(ValueError, match="numeric EEG"):
        _open()


@pytest.mark.parametrize("error", [LostError, LSLTimeoutError])
def test_open_failures_are_retryable_for_both_streams(source, error):
    _, inlet = source
    inlet.info.side_effect = error("unavailable")
    with pytest.raises(ValueError, match="unavailable"):
        _open()
    marker = pylsl.StreamInfo("Events", "Markers", 1, 0, pylsl.cf_string)
    inlet.time_correction.side_effect = error("unavailable")
    with pytest.raises(ValueError, match="unavailable"):
        open_marker_inlet(marker, 0.5)


def test_marker_discovery_requires_an_unambiguous_name(source):
    primary = pylsl.StreamInfo("Events", "Markers", 1, 0, pylsl.cf_string)
    other = pylsl.StreamInfo("Other", "Markers", 1, 0, pylsl.cf_string)
    resolver = Mock()
    resolver.results.return_value = [primary, other, other]
    assert visible_markers(resolver, ["Events", "Other"]) == {"Events": primary}
    open_marker_inlet(primary, 0.5)
    pylsl.StreamInlet.assert_called_once_with(
        primary, processing_flags=pylsl.proc_clocksync
    )
