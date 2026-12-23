"""Band power at each channel."""

import numpy as np


def band_power(window, band):
    """Measure the power of one frequency band at each channel.

    Causal: integrates the precomputed PSD of `window` without looking outside it.
    Called after `EEGWindow` construction on either raw or spatially filtered windows.

    Args:
        window: Filtered `EEGWindow` with `frequencies` `(F,)` in Hz, `psd` `(C, F)`
            in µV²/Hz, and `sampling_rate` in Hz.
        band: `(low, high)` band edges in Hz. `low` is included, `high` is excluded.
            Must satisfy `0 <= low < high <= sampling_rate / 2` and cover at least one
            frequency bin.

    Returns:
        Band power, shape `(C,)`, in dB relative to 1 µV².
    """
    nyquist = window.sampling_rate / 2
    if not (0 <= band[0] < band[1] <= nyquist):
        raise ValueError(
            f"Expected band (low, high) with 0 <= low < high <= {nyquist} Hz, "
            f"received {band}."
        )
    return band_power_from_psd(window.frequencies, window.psd, band)


def band_power_from_psd(frequencies, psd, band):
    """Integrate stored PSDs over one band, for any number of frames at once.

    Stateless: lets the monitor redraw a band power trace for a newly chosen band from
    the PSDs kept in history, without recomputing any spectrum. Gives the same result
    as `band_power` on the window each PSD came from.

    Args:
        frequencies: Frequency axis, shape `(F,)`, in Hz, evenly spaced and increasing,
            as in `EEGWindow.frequencies`.
        psd: Power spectral density, shape `(..., C, F)` in µV²/Hz, for example one
            window `(C, F)` or a stack of frames `(N, C, F)`.
        band: `(low, high)` band edges in Hz. `low` is included, `high` is excluded.
            Must cover at least one frequency bin.

    Returns:
        Band power, shape `(..., C)`, in dB relative to 1 µV².
    """
    frequencies = np.asarray(frequencies)
    psd = np.asarray(psd)
    if frequencies.ndim != 1 or len(frequencies) < 2:
        raise ValueError(
            f"Expected `frequencies` of shape (F,) with F >= 2, "
            f"received {frequencies.shape}."
        )
    if psd.ndim < 2 or psd.shape[-1] != len(frequencies):
        raise ValueError(
            f"Expected `psd` of shape (..., C, {len(frequencies)}), received {psd.shape}."
        )
    low, high = band
    if not low < high:
        raise ValueError(f"Expected band (low, high) with low < high, received {band}.")

    in_band = (frequencies >= low) & (frequencies < high)
    bin_width = frequencies[1] - frequencies[0]
    if not np.any(in_band):
        raise ValueError(
            f"Expected band {band} Hz to include at least one frequency bin, "
            f"received resolution {bin_width} Hz."
        )
    # A flat channel has zero power. Keep its dB value at -inf, not a fake floor.
    with np.errstate(divide="ignore"):
        return 10 * np.log10(psd[..., in_band].sum(axis=-1) * bin_width)
