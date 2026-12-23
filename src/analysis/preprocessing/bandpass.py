"""Causal band-pass filtering for streaming and offline EEG chunks."""

import numpy as np
from scipy.signal import butter, sosfilt, sosfilt_zi

FILTER_ORDER = 2


def bandpass(samples, filter_hz, sampling_rate, state):
    """Band-pass filter new EEG samples, continuing seamlessly from `state`.

    Causal: applies a 2nd-order Butterworth SOS filter forward in time using only
    past and current samples, so chunked processing equals whole-recording processing.
    Called in `Pipeline` on raw EEG chunks before storing into the shared buffer.

    Args:
        samples: Raw EEG, shape `(T, C)` (samples, channels), in µV, with electrode
            DC offsets included. `T` may be `0` when no new samples arrived; `C >= 1`.
        filter_hz: `(low, high)` passband edges in Hz, with `0 < low < high < sampling_rate / 2`.
        sampling_rate: Sampling rate in Hz; must be positive.
        state: Filter state from the previous call, shape `(S, 2, C)` where `S` is the
            number of second-order sections, or `None` on the first call.

    Returns:
        Tuple `(filtered, new_state)` where `filtered` has shape `(T, C)` in µV with
        electrode DC offsets removed, and `new_state` has shape `(S, 2, C)` (or `None`
        if `state` was `None` and `T == 0`).
    """
    if not isinstance(samples, np.ndarray) or samples.ndim != 2 or samples.shape[1] == 0:
        shape = getattr(samples, "shape", type(samples).__name__)
        raise ValueError(
            f"Expected `samples` to be a 2D numpy array (T, C) with C > 0, received {shape}."
        )
    if sampling_rate <= 0:
        raise ValueError(
            f"Expected positive `sampling_rate` in Hz, received {sampling_rate}."
        )
    nyquist = sampling_rate / 2
    if len(filter_hz) != 2 or not (0 < filter_hz[0] < filter_hz[1] < nyquist):
        raise ValueError(
            f"Expected `filter_hz` (low, high) with 0 < low < high < {nyquist} Hz, "
            f"received {filter_hz}."
        )

    sos = butter(FILTER_ORDER, filter_hz, "bandpass", fs=sampling_rate, output="sos")
    expected_state_shape = (sos.shape[0], 2, samples.shape[1])
    if state is not None and (
        not isinstance(state, np.ndarray) or state.shape != expected_state_shape
    ):
        got = getattr(state, "shape", type(state).__name__)
        raise ValueError(
            f"Expected `state` to be None or array of shape {expected_state_shape}, received {got}."
        )
    if samples.shape[0] == 0:
        return samples.copy(), state
    if state is None:
        # Start at steady state for the first sample so DC electrode offsets cause no step transient.
        state = sosfilt_zi(sos)[:, :, None] * samples[0]
    return sosfilt(sos, samples, axis=0, zi=state)
