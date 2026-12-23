"""Read event markers from LSL marker streams."""

import pylsl
from pylsl.util import LostError, TimeoutError as LSLTimeoutError

MARKER_TYPE = "Markers"


def watch_markers():
    """Start watching the network for marker streams in the background.

    Returns:
        A `pylsl.ContinuousResolver` for streams of type `"Markers"`. Pass it to
        `visible_markers` to query the latest results without blocking the UI.
    """
    return pylsl.ContinuousResolver(prop="type", value=MARKER_TYPE)


def visible_markers(resolver, names):
    """Return the wanted marker streams that are visible now, without waiting.

    Args:
        resolver: From `watch_markers`.
        names: Exact stream names to look for.

    Returns:
        Dict of stream name to `pylsl.StreamInfo`, for each wanted name that exactly
        one stream on the network has. Names with no or several streams are left out.
    """
    found = [info for info in resolver.results() if info.name() in names]
    counts = {name: sum(info.name() == name for info in found) for name in names}
    return {info.name(): info for info in found if counts[info.name()] == 1}


def open_marker_inlet(info, timeout_s):
    """Open a found marker stream and synchronize its clock now.

    Uses clock synchronization only: dejitter smooths timestamps assuming a regular
    sampling rate, which an irregular marker stream does not have. Connecting and the
    first clock offset are done here, blocking for about 0.2 s: left to LSL, they
    happen inside the first pull that receives a marker and stall the caller then,
    for example in the middle of a trial.

    Args:
        info: `pylsl.StreamInfo` of the stream, from `visible_markers` or a resolve.
        timeout_s: Longest wait for connecting and for the clock offset, in s.

    Returns:
        A `pylsl.StreamInlet` whose timestamps are local LSL time, the same clock as
        the EEG inlet from `open_eeg`.

    Raises:
        ValueError: The stream is not a 1-channel string stream, or did not answer
            within `timeout_s`.
    """
    if info.channel_format() != pylsl.cf_string or info.channel_count() != 1:
        raise ValueError(
            f"Expected a 1-channel string stream for markers {info.name()!r}, received "
            f"{info.channel_count()} channels of format {info.channel_format()}."
        )
    try:
        inlet = pylsl.StreamInlet(info, processing_flags=pylsl.proc_clocksync)
        inlet.open_stream(timeout_s)
        inlet.time_correction(timeout_s)
    except (LSLTimeoutError, LostError) as exc:
        raise ValueError(
            f"Could not synchronize marker stream {info.name()!r}: {exc}"
        ) from exc
    return inlet


def pull_markers(inlet):
    """Take the markers that have arrived since the last call, without waiting.

    Returns:
        List of `(timestamp, code)` in arrival order: local LSL time in seconds and
        the marker text, such as `"11"`. Empty if nothing arrived.
    """
    samples, timestamps = inlet.pull_chunk()
    return [(float(t), sample[0]) for sample, t in zip(samples, timestamps)]
