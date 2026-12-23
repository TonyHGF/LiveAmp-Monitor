"""Stateful causal stream processor with a shared continuous EEG buffer."""

from bisect import bisect_left
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from analysis.eeg_window import EEGWindow
from analysis.preprocessing.bandpass import bandpass
from analysis.preprocessing.notch import notch

MIN_WINDOW_SAMPLES = 2
HistoryEntry = tuple[float, dict[str, Any]]
ComputeFn = Callable[[EEGWindow, list[HistoryEntry]], dict[str, Any]]


@dataclass(frozen=True)
class ProcessorConfig:
    """Configuration for `StreamProcessor`, loaded from `configs/session.yaml`.

    Attributes:
        filter_hz: `(low, high)` causal band-pass edges in Hz.
        notch_hz: Mains frequency in Hz removed by a causal notch after the band-pass,
            or `None` for no notch.
        notch_q: Quality factor of the notch (`notch_hz / bandwidth`); must be positive.
        buffer_s: Duration of continuous raw/filtered EEG kept in the shared buffer, in s.
        window_s: Duration of each `EEGWindow` sliced for analysis, in s.
        step_s: Advance between consecutive analysis windows, in s.
        history_s: Duration of `(end_time, values)` history kept, in s. Older entries
            are dropped so per-frame arrays such as the PSD cannot grow without bound.
        max_gap_s: Maximum allowed inter-sample timestamp step in s before resetting
            filter and buffer continuity.
    """

    filter_hz: tuple[float, float]
    notch_hz: float | None
    notch_q: float
    buffer_s: float
    window_s: float
    step_s: float
    history_s: float
    max_gap_s: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "filter_hz", tuple(self.filter_hz))
        if self.window_s <= 0 or self.step_s <= 0 or self.buffer_s < self.window_s:
            raise ValueError(
                "Expected 0 < window_s <= buffer_s and step_s > 0, received "
                f"window_s={self.window_s}, buffer_s={self.buffer_s}, step_s={self.step_s}."
            )
        if self.history_s < self.step_s:
            raise ValueError(
                f"Expected `history_s` >= step_s ({self.step_s} s), "
                f"received {self.history_s}."
            )
        if self.notch_q <= 0:
            raise ValueError(f"Expected positive `notch_q`, received {self.notch_q}.")
        if self.max_gap_s <= 0:
            raise ValueError(
                f"Expected positive `max_gap_s` in seconds, received {self.max_gap_s}."
            )


class StreamProcessor:
    """Filter streaming EEG chunks, maintain a shared buffer, and emit `EEGWindow`s.

    Causal state machine with two implicit states governed by `_samples_until_window`:
    - Warming up: fewer than `window_s` continuous samples accumulated since startup,
      `reset()`, or the latest packet-loss gap; appends raw and filtered EEG to the
      shared buffer without emitting windows.
    - Streaming: emits one `EEGWindow` every `step_s` of new continuous samples, calls
      `compute(window, history)`, and appends `(window.end_time, window.values)` to
      history, keeping only the latest `history_s`. Filtered EEG is band-passed, then
      notched at `notch_hz` if set. Any forward timestamp gap `> max_gap_s` resets
      filter state and the
      1 s window countdown (keeping prior samples in the 30 s buffer for `Monitor`) so
      no `EEGWindow` ever spans a dropout.
    """

    def __init__(
        self,
        channel_names: Sequence[str],
        sampling_rate: float,
        config: ProcessorConfig,
        compute: ComputeFn,
        montage: dict[str, tuple[float, float]] | None = None,
    ) -> None:
        """Initialize empty buffers, filter state, and sample-count window cursor.

        Args:
            channel_names: Unique channel names in channel order, length `C` (`C >= 1`).
            sampling_rate: Nominal stream sampling rate in Hz; must be positive.
            config: Filtering, buffer, window, step, and gap settings (`ProcessorConfig`).
            compute: Stateless callback `(window, history) -> values` run on each window.
            montage: Optional mapping from channel name to `(x, y)` unit-head coordinates.
        """
        names = tuple(channel_names)
        if not names or len(set(names)) != len(names):
            raise ValueError(
                f"Expected non-empty unique `channel_names`, received {names}."
            )
        if sampling_rate <= 0:
            raise ValueError(
                f"Expected positive `sampling_rate` in Hz, received {sampling_rate}."
            )
        if config.max_gap_s <= 1.0 / sampling_rate:
            raise ValueError(
                f"Expected `max_gap_s` > sample period {1.0 / sampling_rate:.6f} s, "
                f"received {config.max_gap_s} s."
            )
        if config.notch_hz is not None and not 0 < config.notch_hz < sampling_rate / 2:
            raise ValueError(
                f"Expected 0 < `notch_hz` < {sampling_rate / 2} Hz, "
                f"received {config.notch_hz}."
            )
        if montage is not None and (missing := [ch for ch in names if ch not in montage]):
            raise ValueError(
                f"Expected `montage` to contain {missing}, received {sorted(montage)}."
            )

        window_samples = round(config.window_s * sampling_rate)
        step_samples = round(config.step_s * sampling_rate)
        buffer_samples = round(config.buffer_s * sampling_rate)
        if window_samples < MIN_WINDOW_SAMPLES or step_samples < 1:
            raise ValueError(
                f"Expected window_samples >= {MIN_WINDOW_SAMPLES} and step_samples >= 1, "
                f"received window_samples={window_samples}, step_samples={step_samples}."
            )

        self._channel_names = names
        self._sampling_rate = float(sampling_rate)
        self._config = config
        self._compute = compute
        self._montage = dict(montage) if montage is not None else None
        self._window_samples = window_samples
        self._step_samples = step_samples
        self._buffer_samples = buffer_samples

        self._baseline: dict[str, Any] | None = None
        self._history: list[HistoryEntry] = []
        self.reset()

    @property
    def channel_names(self) -> tuple[str, ...]:
        """Channel names in channel order, length `C`."""
        return self._channel_names

    @property
    def sampling_rate(self) -> float:
        """Nominal sampling rate in Hz."""
        return self._sampling_rate

    @property
    def history(self) -> list[HistoryEntry]:
        """Past `(end_time, values)` entries in chronological order."""
        return list(self._history)

    def reset(self) -> None:
        """Clear the 30 s EEG buffer, filter state, and window countdown; keep `history`."""
        n_channels = len(self._channel_names)
        self._raw = np.empty((0, n_channels), dtype=float)
        self._filtered = np.empty((0, n_channels), dtype=float)
        self._timestamps = np.empty((0,), dtype=float)
        self._reset_continuity()

    def _reset_continuity(self) -> None:
        """Re-enter `WARMING_UP` after a packet-loss gap without erasing the 30 s buffer."""
        self._filter_state: np.ndarray | None = None
        self._notch_state: np.ndarray | None = None
        self._samples_until_window = self._window_samples

    def push(self, samples: np.ndarray, timestamps: np.ndarray) -> list[EEGWindow]:
        """Ingest a new chunk of raw EEG and return all newly emitted `EEGWindow`s.

        Causal: splits the incoming chunk at any packet-loss gap (`dt > max_gap_s`),
        resets filter and window continuity across gaps while keeping prior samples in
        the 30 s buffer, and slices windows strictly by sample count so chunked online
        calls match whole-recording offline calls.

        Args:
            samples: Raw EEG chunk, shape `(T, C)` (samples, channels), in µV, with
                electrode DC offsets included. `T` may be `0`.
            timestamps: Strictly increasing local LSL timestamps, shape `(T,)`, in s.

        Returns:
            Chronological list of `EEGWindow`s produced from this chunk (empty if none).
        """
        # Stage 1: Validate chunk shapes, finite values, and strictly increasing timestamps.
        self._validate_chunk(samples, timestamps)
        if samples.shape[0] == 0:
            return []

        # Stage 2: Check for a packet-loss gap between the buffered tail and this chunk.
        if (
            len(self._timestamps) > 0
            and float(timestamps[0] - self._timestamps[-1]) > self._config.max_gap_s
        ):
            self._reset_continuity()

        # Stage 3: Split the chunk at any internal packet-loss gaps (`dt > max_gap_s`).
        breaks = np.flatnonzero(np.diff(timestamps) > self._config.max_gap_s) + 1
        boundaries = [0, *breaks.tolist(), len(timestamps)]

        # Stage 4: Filter each gap-free segment, emit due windows, and reset across gaps.
        emitted: list[EEGWindow] = []
        for idx in range(len(boundaries) - 1):
            if idx > 0:
                self._reset_continuity()
            start, stop = boundaries[idx], boundaries[idx + 1]
            emitted.extend(
                self._process_continuous_segment(
                    samples[start:stop], timestamps[start:stop]
                )
            )
        return emitted

    def recent_eeg(
        self, seconds: float
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Return copies of the latest `seconds` of raw EEG, filtered EEG, and timestamps.

        Called by `Monitor` to render live-adjustable time spans without coupling to
        `EEGWindow`.

        Args:
            seconds: Visible time span in seconds, with `0 < seconds <= config.buffer_s`.

        Returns:
            Tuple `(raw, filtered, timestamps)` where `raw` and `filtered` have shape
            `(T, C)` in µV and `timestamps` has shape `(T,)` in seconds (`T == 0` when
            empty).
        """
        if not (0 < seconds <= self._config.buffer_s):
            raise ValueError(
                f"Expected 0 < `seconds` <= {self._config.buffer_s} s, received {seconds}."
            )
        if len(self._timestamps) == 0:
            return self._raw.copy(), self._filtered.copy(), self._timestamps.copy()

        cutoff = self._timestamps[-1] - seconds
        first = int(np.searchsorted(self._timestamps, cutoff, side="left"))
        return (
            self._raw[first:].copy(),
            self._filtered[first:].copy(),
            self._timestamps[first:].copy(),
        )

    def _validate_chunk(self, samples: np.ndarray, timestamps: np.ndarray) -> None:
        """Validate chunk shapes, channel count, finite values, and monotonic timestamps."""
        n_channels = len(self._channel_names)
        if (
            not isinstance(samples, np.ndarray)
            or samples.ndim != 2
            or samples.shape[1] != n_channels
        ):
            shape = getattr(samples, "shape", type(samples).__name__)
            raise ValueError(
                f"Expected `samples` of shape (T, {n_channels}), received {shape}."
            )
        if not isinstance(timestamps, np.ndarray) or timestamps.shape != (samples.shape[0],):
            shape = getattr(timestamps, "shape", type(timestamps).__name__)
            raise ValueError(
                f"Expected `timestamps` of shape ({samples.shape[0]},), received {shape}."
            )
        if not np.all(np.isfinite(samples)) or not np.all(np.isfinite(timestamps)):
            raise ValueError(
                "Expected finite `samples` and `timestamps`, received NaN or Inf."
            )
        if len(timestamps) > 1 and np.any(np.diff(timestamps) <= 0):
            raise ValueError("Expected strictly increasing `timestamps` within chunk.")
        if len(timestamps) > 0 and len(self._timestamps) > 0:
            if float(timestamps[0]) <= float(self._timestamps[-1]):
                raise ValueError(
                    f"Expected chunk timestamp > {float(self._timestamps[-1])} s, "
                    f"received {float(timestamps[0])} s."
                )

    def _process_continuous_segment(
        self, raw_seg: np.ndarray, ts_seg: np.ndarray
    ) -> list[EEGWindow]:
        """Filter one gap-free segment, emit all due windows, and trim the 30 s buffer."""
        # 1. Causal band-pass, then the optional mains notch, each continuing its state.
        filtered_seg, self._filter_state = bandpass(
            raw_seg, self._config.filter_hz, self._sampling_rate, self._filter_state
        )
        if self._config.notch_hz is not None:
            filtered_seg, self._notch_state = notch(
                filtered_seg,
                self._config.notch_hz,
                self._config.notch_q,
                self._sampling_rate,
                self._notch_state,
            )

        # 2. Append raw, filtered, and timestamps onto the shared conveyor-belt buffer.
        prev_len = len(self._timestamps)
        combined_raw = np.concatenate([self._raw, raw_seg], axis=0)
        combined_filtered = np.concatenate([self._filtered, filtered_seg], axis=0)
        combined_ts = np.concatenate([self._timestamps, ts_seg], axis=0)

        # 3. Step through every due window position, run `compute`, and log `history`.
        windows: list[EEGWindow] = []
        end_pos = prev_len + self._samples_until_window
        total_len = len(combined_ts)
        while end_pos <= total_len:
            win_samples = combined_filtered[end_pos - self._window_samples : end_pos].T.copy()
            window = EEGWindow(
                samples=win_samples,
                channel_names=self._channel_names,
                sampling_rate=self._sampling_rate,
                end_time=float(combined_ts[end_pos - 1]),
                montage=self._montage,
                baseline=self._baseline,
            )
            values = dict(self._compute(window, self._history))
            window.values = values
            self._history.append((window.end_time, values))
            windows.append(window)
            end_pos += self._step_samples

        # 4. Update countdown cursor and trim history and the shared buffer.
        self._samples_until_window = end_pos - total_len
        self._trim_history()
        self._raw = combined_raw[-self._buffer_samples :]
        self._filtered = combined_filtered[-self._buffer_samples :]
        self._timestamps = combined_ts[-self._buffer_samples :]
        return windows

    def _trim_history(self) -> None:
        """Drop history entries older than `history_s` before the newest entry."""
        if not self._history:
            return
        cutoff = self._history[-1][0] - self._config.history_s
        first = bisect_left(self._history, cutoff, key=lambda entry: entry[0])
        del self._history[:first]