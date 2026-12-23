"""Window features for the EEG monitor."""

from typing import Any

from analysis.eeg_window import EEGWindow
from analysis.features.band_power import band_power
from analysis.preprocessing.laplacian import laplacian
from online.processor import HistoryEntry


def compute(
    window: EEGWindow,
    history: list[HistoryEntry],
    mu_band: tuple[float, float],
    neighbors: dict[str, tuple[str, ...]],
) -> dict[str, Any]:
    """Compute the named feature and analysis values for one `EEGWindow`.

    Causal and stateless: reads only `window` and past `history` without mutating
    either. Bound with `functools.partial` in `main` and called by `StreamProcessor`
    once per emitted window.

    Args:
        window: Band-pass filtered `EEGWindow` with `samples` `(C, T)` in µV (DC
            offsets removed), `frequencies` `(F,)` in Hz, and `psd` `(C, F)` in µV²/Hz.
        history: Chronological `(end_time, values)` entries from earlier windows.
        mu_band: `(low, high)` mu frequency band edges in Hz, from `session.yaml`.
        neighbors: Channel name to its Laplacian neighbors, from
            `laplacian_neighbors`; covers every channel of the window. A channel
            with no neighbors keeps its own signal in `psd_lap`.

    Returns:
        Mapping, every array ordered like `window.channel_names`:
        - `mu_power` `(C,)` in dB re 1 µV²;
        - `psd` `(C, F)` in µV²/Hz, the window's own PSD, kept so the monitor can draw
          any band later with `band_power_from_psd`;
        - `psd_lap` `(C, F)` in µV²/Hz, the PSD of the window's local Laplacian, on
          the same frequencies. It cannot be derived from `psd` (that would need
          cross-spectra), so it is computed from the Laplacian samples with the same
          PSD method.
    """
    lap = EEGWindow(
        samples=laplacian(window.samples, window.channel_names, neighbors),
        channel_names=window.channel_names,
        sampling_rate=window.sampling_rate,
        end_time=window.end_time,
    )
    return {
        "mu_power": band_power(window, mu_band),
        "psd": window.psd,
        "psd_lap": lap.psd,
    }
