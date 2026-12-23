"""Runtime stream-stall and signal-quality watchdog with edge deduplication."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np

from online.check_stream.inspect import (
    MIN_INSPECT_SAMPLES,
    QualityIssue,
    QualityThresholds,
    scan_runtime_issues,
)

STALL_KEY = "E1_stream_stall:stream"


@dataclass(frozen=True)
class WatchdogConfig:
    """Timing configuration for `StreamWatchdog`, loaded from `configs/session.yaml`.

    Attributes:
        stall_s: Maximum LSL time in seconds with zero arriving samples before emitting
            a `"started"` stall event.
        interval_s: Minimum stream-time interval in seconds between signal-quality scans.
        window_s: Minimum duration in seconds of raw EEG required in a buffer slice
            before running a signal-quality scan.
        start_scans: Consecutive scans an issue must be found in before it starts.
        clear_scans: Consecutive scans an active issue must be absent from before it
            resolves. Together with `start_scans`, this keeps a value hovering near its
            limit from flooding the log.
    """

    stall_s: float
    interval_s: float
    window_s: float
    start_scans: int
    clear_scans: int

    def __post_init__(self) -> None:
        if self.stall_s <= 0 or self.interval_s <= 0 or self.window_s <= 0:
            raise ValueError(
                "Expected positive `stall_s`, `interval_s`, and `window_s`, received "
                f"stall_s={self.stall_s}, interval_s={self.interval_s}, window_s={self.window_s}."
            )
        if self.start_scans < 1 or self.clear_scans < 1:
            raise ValueError(
                "Expected `start_scans` >= 1 and `clear_scans` >= 1, received "
                f"start_scans={self.start_scans}, clear_scans={self.clear_scans}."
            )


@dataclass(frozen=True)
class HealthEvent:
    """Edge-triggered health state transition emitted when a fault starts or resolves.

    Attributes:
        timestamp: Local LSL timestamp of the transition, in seconds.
        status: `"started"` when an issue first appears, `"resolved"` when it clears.
        key: Stable issue key (`code:target`, e.g., `"W4_noisy:C3"`).
        message: Human-readable description of the transition.
        duration_s: For `"started"`, how long the issue had already been seen; for
            `"resolved"`, how long it lasted from first sight to resolution. In seconds.
    """

    timestamp: float
    status: Literal["started", "resolved"]
    key: str
    message: str
    duration_s: float = 0.0

    @property
    def marker_text(self) -> str:
        """Compact LSL marker label `<status>:<key>` ready for `marker_outlet`."""
        return f"{self.status}:{self.key}"


class StreamWatchdog:
    """Track live stream stalls and periodic signal-quality transitions without LSL I/O.

    Decoupled from both `StreamProcessor` and LSL outlets: receives sample counts and
    slices of the shared raw EEG buffer, deduplicates persistent faults, and returns
    `HealthEvent` transitions so the caller can publish markers and update `Monitor`.
    """

    def __init__(
        self,
        channel_names: Sequence[str],
        sampling_rate: float,
        config: WatchdogConfig,
        thresholds: QualityThresholds,
        montage: dict[str, tuple[float, float]] | None = None,
    ) -> None:
        """Initialize watchdog timers and empty active-issue set.

        Args:
            channel_names: Unique channel names in channel order, length `C`.
            sampling_rate: Nominal stream sampling rate in Hz; must be positive.
            config: Stall timeout and scan-cadence settings (`WatchdogConfig`).
            thresholds: Signal-quality thresholds (`QualityThresholds`).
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

        self._channel_names = names
        self._sampling_rate = float(sampling_rate)
        self._config = config
        self._thresholds = thresholds
        self._montage = dict(montage) if montage is not None else None
        self.reset()

    @property
    def window_s(self) -> float:
        """Duration in seconds to request from `processor.recent_eeg(watchdog.window_s)`."""
        return self._config.window_s

    @property
    def active_issues(self) -> dict[str, str]:
        """Currently active `{key: message}` faults and warnings for live UI display."""
        return dict(self._active_issues)

    def reset(self) -> None:
        """Clear stall timer, inspection cursor, and active and pending issue state."""
        self._last_arrival_clock: float | None = None
        self._is_stalled = False
        self._last_inspect_ts: float | None = None
        self._active_issues: dict[str, str] = {}
        # Signal-quality issues only (the stall has its own timer):
        self._pending: dict[str, tuple[float, int]] = {}  # key -> (first seen, scans)
        self._active_since: dict[str, float] = {}  # key -> first seen
        self._absent_scans: dict[str, int] = {}  # active key -> scans without it

    def check_stall(self, n_new_samples: int, now_s: float) -> list[HealthEvent]:
        """Update sample-arrival clock and emit an event if the stream stalls or resumes.

        Args:
            n_new_samples: Number of samples returned by the latest `pull_eeg` call.
            now_s: Current local LSL clock (`pylsl.local_clock()`) in seconds.

        Returns:
            Single-element list on stall start or recovery, otherwise `[]`.
        """
        if n_new_samples < 0 or not np.isfinite(now_s):
            raise ValueError(
                f"Expected n_new_samples >= 0 and finite `now_s`, "
                f"received n_new_samples={n_new_samples}, now_s={now_s}."
            )
        if n_new_samples > 0:
            silence_s = float(now_s) - (self._last_arrival_clock or float(now_s))
            self._last_arrival_clock = float(now_s)
            if self._is_stalled:
                self._is_stalled = False
                self._active_issues.pop(STALL_KEY, None)
                return [
                    HealthEvent(
                        float(now_s),
                        "resolved",
                        STALL_KEY,
                        "EEG stream resumed receiving samples.",
                        silence_s,
                    )
                ]
            return []

        if self._last_arrival_clock is None:
            self._last_arrival_clock = float(now_s)
            return []
        silence_s = float(now_s) - self._last_arrival_clock
        if not self._is_stalled and silence_s > self._config.stall_s:
            self._is_stalled = True
            msg = f"No EEG samples received for {silence_s:.2f} s (> {self._config.stall_s} s)."
            self._active_issues[STALL_KEY] = msg
            return [HealthEvent(float(now_s), "started", STALL_KEY, msg, silence_s)]
        return []

    def should_inspect(self, latest_timestamp: float) -> bool:
        """Return whether `interval_s` of stream time has elapsed since the last scan."""
        if self._last_inspect_ts is None:
            return True
        return (latest_timestamp - self._last_inspect_ts) >= self._config.interval_s

    def inspect_buffer(
        self, raw_samples: np.ndarray, timestamps: np.ndarray
    ) -> list[HealthEvent]:
        """Scan a raw buffer slice and emit edge events for newly started/resolved issues.

        Args:
            raw_samples: Raw EEG from the shared buffer, shape `(T, C)`, in µV.
            timestamps: Local LSL sample timestamps, shape `(T,)`, in seconds.

        Returns:
            Chronological `HealthEvent`s for issues that just started or resolved.
        """
        if len(timestamps) < MIN_INSPECT_SAMPLES:
            return []
        latest_ts = float(timestamps[-1])
        span_s = latest_ts - float(timestamps[0])
        if span_s < self._config.window_s * (1.0 - self._thresholds.rate_tolerance):
            return []
        if not self.should_inspect(latest_ts):
            return []

        self._last_inspect_ts = latest_ts
        found = scan_runtime_issues(
            raw_samples,
            timestamps,
            self._channel_names,
            self._sampling_rate,
            self._thresholds,
            montage=self._montage,
        )
        return self._diff_issues(found, latest_ts)

    def _diff_issues(
        self, current_issues: tuple[QualityIssue, ...], timestamp: float
    ) -> list[HealthEvent]:
        """Apply one scan's issues with hysteresis and return started/resolved events."""
        current = {issue.key: issue.message for issue in current_issues}
        return [
            *self._start_persistent(current, timestamp),
            *self._resolve_cleared(current, timestamp),
        ]

    def _start_persistent(
        self, current: dict[str, str], timestamp: float
    ) -> list[HealthEvent]:
        """Start issues found in `start_scans` consecutive scans; refresh active ones."""
        # A pending issue must be seen in consecutive scans, so a miss starts it over.
        self._pending = {k: v for k, v in self._pending.items() if k in current}
        events: list[HealthEvent] = []
        for key, message in sorted(current.items()):
            self._absent_scans.pop(key, None)
            if key in self._active_since:
                self._active_issues[key] = message
                continue
            first_seen, scans = self._pending.get(key, (timestamp, 0))
            if scans + 1 < self._config.start_scans:
                self._pending[key] = (first_seen, scans + 1)
                continue
            self._pending.pop(key, None)
            self._active_since[key] = first_seen
            self._active_issues[key] = message
            events.append(
                HealthEvent(timestamp, "started", key, message, timestamp - first_seen)
            )
        return events

    def _resolve_cleared(
        self, current: dict[str, str], timestamp: float
    ) -> list[HealthEvent]:
        """Resolve active issues absent from `clear_scans` consecutive scans."""
        events: list[HealthEvent] = []
        for key in sorted(set(self._active_since) - set(current)):
            absent = self._absent_scans.get(key, 0) + 1
            if absent < self._config.clear_scans:
                self._absent_scans[key] = absent
                continue
            self._absent_scans.pop(key, None)
            self._active_issues.pop(key, None)
            first_seen = self._active_since.pop(key)
            events.append(
                HealthEvent(
                    timestamp,
                    "resolved",
                    key,
                    f"{key} returned to normal.",
                    timestamp - first_seen,
                )
            )
        return events
