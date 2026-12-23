"""One time-slice of filtered EEG and its power spectral density."""

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy.signal import periodogram


@dataclass
class EEGWindow:
    """One sliding window of band-pass filtered EEG at a single timestamp.

    Created by `StreamProcessor` every `step_s` seconds after continuous band-pass
    filtering, or constructed directly by spatial transforms (e.g., local Laplacian)
    and tests. Computes the Hann-windowed PSD once at creation; does not modify
    `samples` in place.

    Attributes:
        samples: Band-pass filtered EEG, shape `(C, T)` (channels, time), in µV,
            with electrode offsets removed.
        channel_names: Channel names in channel order, length `C`, with no duplicates.
        sampling_rate: Sampling rate in Hz; must be positive.
        end_time: Local LSL timestamp of the last sample in `samples`, in seconds.
        montage: Optional mapping from channel name to `(x, y)` head coordinates
            (unit circle, nose at `(0, 1)`). If given, must cover every name in
            `channel_names`.
        baseline: Rest-reference values passed in by `StreamProcessor`, or `None`
            until rest has ended.
        values: Named feature/analysis results for this window, written by
            `StreamProcessor`.
        frequencies: Frequency axis of `psd`, shape `(F,)`, in Hz.
        psd: Power spectral density of `samples`, shape `(C, F)`, in µV²/Hz
            (Hann-windowed periodogram).
    """

    samples: np.ndarray
    channel_names: tuple[str, ...]
    sampling_rate: float
    end_time: float
    montage: dict[str, tuple[float, float]] | None = None
    baseline: dict[str, Any] | None = None
    values: dict[str, Any] = field(default_factory=dict)
    frequencies: np.ndarray = field(init=False)
    psd: np.ndarray = field(init=False)

    def __post_init__(self) -> None:
        self.channel_names = tuple(self.channel_names)
        if not isinstance(self.samples, np.ndarray) or self.samples.ndim != 2:
            shape = getattr(self.samples, "shape", type(self.samples).__name__)
            raise ValueError(
                f"Expected `samples` to be a 2D numpy array (C, T), received {shape}."
            )
        n_channels, n_samples = self.samples.shape
        if n_channels == 0 or n_samples == 0:
            raise ValueError(
                f"Expected non-empty `samples` (C, T), received shape {self.samples.shape}."
            )
        if len(self.channel_names) != n_channels:
            raise ValueError(
                f"Expected {n_channels} channel names, received {len(self.channel_names)}."
            )
        if len(set(self.channel_names)) != len(self.channel_names):
            raise ValueError(
                f"Expected unique channel names, received {self.channel_names}."
            )
        if self.sampling_rate <= 0:
            raise ValueError(
                f"Expected positive `sampling_rate` in Hz, received {self.sampling_rate}."
            )
        if self.montage is not None:
            missing = [
                name for name in self.channel_names if name not in self.montage
            ]
            if missing:
                raise ValueError(
                    f"Expected `montage` to contain {missing}, "
                    f"received {sorted(self.montage)}."
                )

        self.frequencies, self.psd = periodogram(
            self.samples, self.sampling_rate, window="hann", scaling="density"
        )

    @property
    def duration_s(self) -> float:
        """Window duration in seconds (`T / sampling_rate`)."""
        return self.samples.shape[1] / self.sampling_rate