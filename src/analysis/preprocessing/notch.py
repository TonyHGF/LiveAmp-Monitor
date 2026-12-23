"""Causal notch filtering of mains interference for streaming and offline EEG chunks."""

import numpy as np
from scipy.signal import iirnotch, sosfilt, sosfilt_zi, tf2sos


def notch(samples, notch_hz, quality, sampling_rate, state):
    """Remove one mains frequency from EEG samples, continuing seamlessly from `state`.

    Causal: applies a second-order IIR notch forward in time using only past and
    current samples, so chunked processing equals whole-recording processing. Called
    in `StreamProcessor` right after `bandpass`, on the filtered EEG that analysis
    and the monitor read. The line-noise quality check runs on raw EEG instead, so
    this filter never hides poor electrode contact.

    Args:
        samples: Band-pass filtered EEG, shape `(T, C)` (samples, channels), in µV.
            `T` may be `0` when no new samples arrived; `C >= 1`.
        notch_hz: Mains frequency to remove in Hz, with `0 < notch_hz < sampling_rate / 2`.
        quality: Quality factor `Q = notch_hz / bandwidth`; must be positive. Higher
            values give a narrower notch.
        sampling_rate: Sampling rate in Hz; must be positive.
        state: Filter state from the previous call, shape `(1, 2, C)`, or `None` on the
            first call.

    Returns:
        Tuple `(filtered, new_state)` where `filtered` has shape `(T, C)` in µV and
        `new_state` has shape `(1, 2, C)` (or `None` if `state` was `None` and `T == 0`).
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
    if not 0 < notch_hz < sampling_rate / 2:
        raise ValueError(
            f"Expected 0 < `notch_hz` < {sampling_rate / 2} Hz, received {notch_hz}."
        )
    if quality <= 0:
        raise ValueError(f"Expected positive `quality`, received {quality}.")

    sos = tf2sos(*iirnotch(notch_hz, quality, fs=sampling_rate))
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
        # The notch passes DC with unit gain, so steady state at the first sample avoids
        # a start-up transient.
        state = sosfilt_zi(sos)[:, :, None] * samples[0]
    return sosfilt(sos, samples, axis=0, zi=state)
