"""Read EEG from an LSL stream."""

from dataclasses import dataclass

import numpy as np
import pylsl
from pylsl.util import LostError, TimeoutError as LSLTimeoutError

from tools.cap_check import CapMismatch, check_stream_labels

SIMULATED_FROM_KEY = "simulated_from"
# The bundled 50 Hz notch needs a Nyquist frequency strictly above 50 Hz.
MIN_RATE_HZ = 100.0

# casefold() turns both Unicode micro signs into the Greek letter mu (\u03bc).
MICROVOLTS_PER_UNIT = {
    "microvolts": 1.0,
    "uv": 1.0,
    "\u03bcv": 1.0,
    "millivolts": 1e3,
    "mv": 1e3,
    "volts": 1e6,
    "v": 1e6,
}


@dataclass(frozen=True)
class EEGStream:
    """An open EEG stream, limited to the chosen electrodes."""

    inlet: pylsl.StreamInlet
    channel_names: tuple[str, ...]
    sampling_rate: float
    columns: tuple[int, ...]
    microvolts_per_unit: np.ndarray
    # Optional replay metadata from an external source.
    simulated_from: str | None


def open_eeg(cap, wait_s, cap_file, picker):
    """Find the cap's LSL stream by name, check its channels and open it.

    Args:
        cap: Parsed cap file: `stream_name`, `electrodes` (channel label in the stream
            to 10-10 name, such as `EEG 1_6` to `C3`) and optional `ignored` (labels
            of channels that are not electrodes).
        wait_s: Timeout in seconds for discovery and for fetching metadata.
        cap_file: How to name the cap file in messages.
        picker: How to name the electrode picker in messages.

    Returns:
        An `EEGStream` with channels in the order of `electrodes`. Its
        `simulated_from` is set if the publisher identifies a replay.

    Raises:
        CapMismatch: The stream's labels are not exactly `electrodes` plus `ignored`,
            a configuration error; nothing is dropped silently.
        ValueError: The stream is unavailable or has unsupported format, rate or units.
    """
    stream_name, electrodes = cap["stream_name"], cap["electrodes"]
    try:
        inlet, info = _connect(stream_name, wait_s)
    except (LSLTimeoutError, LostError) as exc:
        raise ValueError(f"Could not open EEG stream {stream_name!r}: {exc}") from exc
    stream_labels = info.get_channel_labels() or []
    if len(stream_labels) != info.channel_count():
        raise ValueError(
            f"Expected {info.channel_count()} EEG stream labels, received "
            f"{len(stream_labels)}. Check the connector's channel labels."
        )
    if problems := check_stream_labels(
        stream_name,
        stream_labels,
        electrodes,
        cap.get("ignored") or [],
        cap_file,
        picker,
    ):
        raise CapMismatch(problems)

    columns = tuple(stream_labels.index(label) for label in electrodes)
    stream_units = info.get_channel_units() or []
    if len(stream_units) != len(stream_labels):
        raise ValueError("Incomplete channel units. Set each EEG unit to V, mV or µV.")
    units = [(stream_units[column] or "").strip().casefold() for column in columns]
    if unknown := set(units) - set(MICROVOLTS_PER_UNIT):
        raise ValueError(
            f"Expected EEG units in volts, mV or µV, received {sorted(unknown)}."
        )

    return EEGStream(
        inlet=inlet,
        channel_names=tuple(electrodes.values()),
        sampling_rate=info.nominal_srate(),
        columns=columns,
        microvolts_per_unit=np.array([MICROVOLTS_PER_UNIT[unit] for unit in units]),
        # The full `desc` is only in `inlet.info()`, not in the resolved info.
        simulated_from=info.desc().child_value(SIMULATED_FROM_KEY) or None,
    )


def _connect(name, wait_s):
    """Open exactly one named numeric source and wait a bounded time for metadata."""
    found = pylsl.resolve_streams(wait_s)
    matches = [info for info in found if info.name() == name]
    if len(matches) != 1:
        # Unrelated streams may contain identifying names. Keep them out of logs.
        raise ValueError(
            f"Expected one LSL stream named {name!r}, received {len(matches)}. "
            "Check the stream name and close any duplicate publishers."
        )
    source = matches[0]
    if source.channel_format() in (pylsl.cf_string, pylsl.cf_undefined):
        raise ValueError(
            f"Expected a numeric EEG stream, received format {source.channel_format()}."
        )
    rate = source.nominal_srate()
    if not np.isfinite(rate) or rate <= MIN_RATE_HZ:
        raise ValueError(
            f"Expected a regular EEG sampling rate above {MIN_RATE_HZ:g} Hz "
            f"for the 50 Hz notch, received {rate:g} Hz."
        )
    inlet = pylsl.StreamInlet(
        source, processing_flags=pylsl.proc_clocksync | pylsl.proc_dejitter
    )
    return inlet, inlet.info(timeout=wait_s)


def pull_eeg(stream):
    """Take the samples that have arrived since the last call, without waiting.

    Returns:
        Raw samples (time, channels) in µV, electrode offsets included, and their
        local LSL timestamps (time,) in seconds. Both are empty if nothing arrived.
    """
    samples, timestamps = stream.inlet.pull_chunk()
    samples = np.reshape(samples, (len(timestamps), stream.inlet.channel_count))
    return samples[:, stream.columns] * stream.microvolts_per_unit, np.array(timestamps)
