"""Live monitor session: the one stateful object between LSL and the monitor window.

`MonitorSession.tick()` runs every `update_s` from a Qt timer. It connects to the EEG
and marker streams, processes new samples, checks signal quality and writes the
outputs log. The window only reads from the session through its query methods; the
session does not know the window exists.

Stream and signal problems never stop the session: they are logged and shown. A
configuration error stops processing but not the session: nothing is
computed or shown, and the log says why. An unexpected exception is a bug and
propagates.
"""

import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
import pylsl
from pylsl.util import LostError, TimeoutError as LSLTimeoutError

from analysis.features.band_power import band_power_from_psd

# Imported under another name: `laplacian` is also the flag of the EEG queries.
from analysis.preprocessing.laplacian import laplacian as laplacian_of
from online.capture import Capture
from online.check_stream.inspect import QualityThresholds
from online.check_stream.watchdog import (
    STALL_KEY,
    HealthEvent,
    StreamWatchdog,
    WatchdogConfig,
)
from online.lsl.eeg_input import open_eeg, pull_eeg
from online.lsl.marker_input import (
    open_marker_inlet,
    pull_markers,
    visible_markers,
    watch_markers,
)
from online.outputs_log import append_lines, format_line, health_line_parts, severity
from online.processor import ComputeFn, ProcessorConfig, StreamProcessor
from tools.cap_check import CapConfig, CapMismatch
from tools.ten_ten import head_position
from tools.units import db_to_power

WAITING, RUNNING, STALLED = "waiting", "running", "stalled"
CONFIG_ERROR = "config_error"
CONFIG_TARGET = "config"  # log target of configuration errors
PSD_KEY, PSD_LAP_KEY = "psd", "psd_lap"


@dataclass(frozen=True)
class SessionStatus:
    """What the status bar shows.

    Attributes:
        state: `"waiting"` (no EEG stream yet), `"running"`, `"stalled"` or
            `"config_error"` (the configuration does not match; nothing is processed).
        stream_name: Configured EEG stream name.
        channel_count: Channels in use, 0 while waiting.
        sampling_rate: Nominal rate in Hz, 0 while waiting.
        latest_time: Local LSL time of the newest sample in s, or `None`.
        marker_streams: Names of the marker streams that are open, in config order.
    """

    state: str
    stream_name: str
    channel_count: int
    sampling_rate: float
    latest_time: float | None
    marker_streams: tuple[str, ...]


@dataclass
class IssueSpan:
    """When one signal issue was active, for shading in the monitor.

    Attributes:
        key: Issue key `code:target`, e.g. `"W1_line_noise:Cz"`.
        target: Channel name, or `"stream"`.
        severity: `"error"` or `"warning"`.
        start: Local LSL time the issue was first seen, in s.
        end: Local LSL time it resolved, in s, or `None` while active.
    """

    key: str
    target: str
    severity: str
    start: float
    end: float | None


class MonitorSession:
    """Receive, process, check and log one monitoring session.

    Called from the Qt main thread only: `tick()` by the data timer, the query
    methods by the draw timer. Times returned by queries are local LSL times in s;
    views subtract `status.latest_time` to place them on a "seconds ago" axis.
    """

    def __init__(
        self,
        cap: CapConfig,
        session: dict[str, Any],
        markers: dict[str, Any],
        compute: ComputeFn,
        neighbors: dict[str, tuple[str, ...]],
        log_path,
        demo_source=None,
    ) -> None:
        """Prepare an unconnected session and start its log file.

        Args:
            cap: The cap file, its names for messages and its start-up problems.
            session: Parsed `session.yaml`.
            markers: Parsed `markers.yaml`. Markers are read from `stream_name`
                (external, e.g. the simulator) and `app_stream_name` (sent by
                an external task), both over LSL, plus the event codes.
            compute: Stateless `(window, history) -> values` run on each window. Its
                values must include `psd` and `psd_lap`, each `(C, F)` in µV²/Hz, for
                the band power and spectrum queries.
            neighbors: Channel name to its Laplacian neighbors, from
                `laplacian_neighbors`, the same as `compute` uses; an empty tuple
                for a channel shown raw in Lap mode.
            log_path: Session log file.
            demo_source: Optional synthetic input. Disables LSL discovery.
        """
        self._cap_config = cap
        self._cap = cap.cap
        self._settings = session
        self._marker_names = (markers["stream_name"], markers["app_stream_name"])
        self._marker_codes = {
            str(code): text for code, text in markers["codes"].items()
        }
        self._compute = compute
        self._neighbors = dict(neighbors)
        self._thresholds = QualityThresholds(**session["stream_check"])
        self._blocked = bool(cap.problems)
        # Positions come from the 10-10 table, not the cap file.
        self._montage = (
            {}
            if self._blocked
            else {
                name: head_position(name) for name in self._cap["electrodes"].values()
            }
        )
        self._log_path = log_path
        self._log_lines: deque[str] = deque(maxlen=session["log_lines_kept"])
        self._log_count = 0
        self.capture = Capture(self._log, self._thresholds.max_gap_s)

        self._stream = None
        self._processor: StreamProcessor | None = None
        self._watchdog: StreamWatchdog | None = None
        # Watches in the background, so looking for marker streams never blocks.
        self._demo = demo_source
        self._marker_resolver = None if demo_source is not None else watch_markers()
        self._marker_inlets: dict[str, Any] = {}
        self._next_marker_try: dict[str, float] = {}
        self._next_eeg_search = 0.0
        self._last_search_error: str | None = None
        self._mismatch = False
        self._last_pushed: float | None = None
        self._frequencies: np.ndarray | None = None
        self._markers: list[tuple[float, str]] = []
        self._spans: list[IssueSpan] = []
        self._log("stream", "Session started.")
        if self._blocked:
            self._log_problems(cap.problems)
            self._log(CONFIG_TARGET, "No data is processed. Fix the files and restart.")
        elif demo_source is not None:
            self._log("stream", "DEMO: synthetic data generated locally.")
            self._attach(demo_source)
        else:
            self._log("stream", f"Waiting for {self._cap['stream_name']!r}.")

    # ----- Driven by the data timer -------------------------------------------------

    def tick(self) -> None:
        """Do one pass: connect if needed, then pull, process, check and log."""
        if self._blocked:
            return
        now = time.monotonic()
        if self._stream is None:
            if now >= self._next_eeg_search:
                self._search_eeg(now)
            return
        if self._demo is None:
            self._connect_markers(now)
            self._pull_markers()
        try:
            self._pull_eeg()
        except (LostError, LSLTimeoutError) as exc:
            self.capture.finish(interrupted=True)
            self._log("stream", f"Connection lost. Searching again. {exc}")
            self._stream = self._processor = self._watchdog = None
            self._last_pushed = self._frequencies = None
            self._spans.clear()
            self._markers.clear()
            self._marker_inlets.clear()
        self.capture.poll()
        self._trim()

    def close(self) -> None:
        """Write the closing log line. Called once when the window closes."""
        self.capture.finish(interrupted=True)
        self._log("stream", "Session ended.")

    def start_recording(self, parent):
        """Start a fresh recording using the exact active input order."""
        if self.capture.active:
            return
        simulated = self._demo is not None or bool(
            getattr(self._stream, "simulated_from", None)
        )
        self.capture.start(parent, self.channel_names, self.status, simulated)

    def manual_marker(self, timestamp, label, wall_time):
        """Display and record the key-down timestamp supplied by the marker editor."""
        label = label.strip()
        if not label or self.capture.finishing:
            return
        if self.capture.submit(timestamp, label, wall_time, "manual"):
            # A manually entered number need not have the meaning assigned to
            # the same code in an external experiment.
            self._markers.append((timestamp, label))
            self._log("manual", f"{timestamp:.6f} s  {label}")

    # ----- Queries for the window ---------------------------------------------------

    @property
    def status(self) -> SessionStatus:
        """Current connection state and stream metadata."""
        if self._stream is None:
            state = CONFIG_ERROR if self._blocked or self._mismatch else WAITING
            return SessionStatus(
                state, str(self._cap.get("stream_name")), 0, 0.0, None, ()
            )
        stalled = STALL_KEY in self._watchdog.active_issues
        return SessionStatus(
            STALLED if stalled else RUNNING,
            self._cap["stream_name"],
            len(self._stream.channel_names),
            self._stream.sampling_rate,
            self._last_pushed,
            ("Demo",)
            if self._demo
            else tuple(
                name for name in self._marker_names if name in self._marker_inlets
            ),
        )

    @property
    def channel_names(self) -> tuple[str, ...]:
        """Channel names in stream order, empty while waiting."""
        return () if self._stream is None else self._stream.channel_names

    @property
    def cap_electrodes(self) -> tuple[str, ...]:
        """The cap's 10-10 names in input order, known before any stream; empty
        while the cap file has configuration errors."""
        return () if self._blocked else tuple(self._cap["electrodes"].values())

    @property
    def laplacian_neighbors(self) -> dict[str, tuple[str, ...]]:
        """Channel name to the neighbors its Laplacian uses; empty means shown raw."""
        return dict(self._neighbors)

    @property
    def montage(self) -> dict[str, tuple[float, float]]:
        """Electrode name to `(x, y)` head coordinates (unit circle, nose up)."""
        return dict(self._montage)

    @property
    def log_path(self):
        """Path of this session's log file."""
        return self._log_path

    @property
    def log_count(self) -> int:
        """Total log lines written so far, so views can tell when to update."""
        return self._log_count

    @property
    def log_lines(self) -> list[str]:
        """The most recent log lines, oldest first (at most `log_lines_kept`)."""
        return list(self._log_lines)

    def eeg(
        self, seconds: float, raw: bool, laplacian: bool = False
    ) -> tuple[np.ndarray, np.ndarray]:
        """Return the latest EEG for drawing.

        Args:
            seconds: Span to return, `0 < seconds <= pipeline.buffer_s`.
            raw: `True` for raw EEG with each channel's mean over the span removed
                (electrode offsets reach about 90 mV); `False` for filtered EEG.
            laplacian: `True` to return each channel's local Laplacian of that EEG
                instead. Applied when read: it is instantaneous and linear, so it
                needs no state and commutes with the filter and the mean removal.

        Returns:
            `(samples, times)`: samples `(T, C)` in µV in stream channel order, and
            local LSL times `(T,)` in s. Empty while waiting.
        """
        if self._processor is None:
            return np.empty((0, 0)), np.empty(0)
        raw_eeg, filtered, times = self._processor.recent_eeg(seconds)
        samples = filtered
        if raw and len(times) > 0:
            samples = raw_eeg - raw_eeg.mean(axis=0)
        elif raw:
            samples = raw_eeg
        if not laplacian or len(times) == 0:
            return samples, times
        # The buffer is (T, C); `laplacian_of` works on (C, T).
        lap = laplacian_of(samples.T, self.channel_names, self._neighbors)
        return lap.T, times

    def band_power_trace(
        self,
        channel: str,
        band: tuple[float, float],
        seconds: float,
        laplacian: bool = False,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Band power of one channel over the latest `seconds`, from stored PSDs.

        Args:
            channel: Channel name.
            band: `(low, high)` in Hz, covering at least one frequency bin.
            seconds: Span to return, at most `pipeline.history_s`.
            laplacian: `True` for the channel's local Laplacian (`psd_lap`).

        Returns:
            `(times, power)`: frame end times `(N,)` in local LSL s and band power
            `(N,)` in dB re 1 µV². Empty until the first frame.
        """
        entries = self._recent_history(seconds)
        if not entries or channel not in self.channel_names:
            return np.empty(0), np.empty(0)
        column = self.channel_names.index(channel)
        # One channel only: (N, 1, F) instead of (N, C, F) keeps this cheap at 20 fps.
        key = PSD_LAP_KEY if laplacian else PSD_KEY
        psd = np.stack([values[key][column : column + 1] for _, values in entries])
        power = band_power_from_psd(self._frequencies, psd, band)
        return np.array([t for t, _ in entries]), power[:, 0]

    def band_power_frames(
        self,
        band: tuple[float, float],
        span_s: float,
        offset_s: float = 0.0,
        laplacian: bool = False,
    ) -> np.ndarray | None:
        """Band power of the frames whose windows lie in a span of `span_s` that ends
        `offset_s` before the newest window's end.

        A frame belongs to the span when its whole window lies inside
        `[newest - offset_s - span_s, newest - offset_s]`. With 1 s windows every 0.1 s:

        - `span_s = 2, offset_s = 0`: the 11 newest frames (the "now" of the topomaps);
        - `span_s = 5, offset_s = 2`: the 41 frames ending 2 to 6 s before the newest
          one (the map A reference).

        Called by the monitor's topomaps on every topomap redraw. Reads only history.

        Args:
            band: `(low, high)` band edges in Hz.
            span_s: Length of the span in s; at least one window (`pipeline.window_s`).
            offset_s: How far the span's end lies before the newest window's end, in s.
            laplacian: `True` for the channels' local Laplacians (`psd_lap`).

        Returns:
            Band power `(N, C)` in µV², stream channel order, oldest frame first, or
            `None` while those frames do not all exist: after connecting, and after a
            gap reset until enough new frames have arrived.
        """
        frames = self._span_frames(span_s, offset_s)
        if frames is None:
            return None
        key = PSD_LAP_KEY if laplacian else PSD_KEY
        psd = np.stack([values[key] for values in frames])
        return db_to_power(band_power_from_psd(self._frequencies, psd, band))

    def spectrum(self, channel: str, laplacian: bool) -> tuple[np.ndarray, np.ndarray]:
        """Mean PSD of one channel over the last `spectrum.average_s`.

        The frames are those whose whole window lies in that span, as for the
        topomaps (`band_power_frames`); their PSDs are averaged in µV²/Hz. Called by
        the power panels in frequency view on every redraw. Reads only history.

        Args:
            channel: Channel name.
            laplacian: `True` for the channel's local Laplacian (`psd_lap`).

        Returns:
            `(frequencies, psd)`: frequencies `(F,)` in Hz and mean PSD `(F,)` in
            µV²/Hz. Empty arrays until the span holds enough frames, and for an
            unknown channel.
        """
        settings = self._settings["spectrum"]
        frames = self._span_frames(settings["average_s"], 0.0)
        if frames is None or channel not in self.channel_names:
            return np.empty(0), np.empty(0)
        column = self.channel_names.index(channel)
        key = PSD_LAP_KEY if laplacian else PSD_KEY
        psd = np.mean([values[key][column] for values in frames], axis=0)
        return self._frequencies, psd

    def markers(self, seconds: float) -> list[tuple[float, str]]:
        """Markers of the latest `seconds` as `(time, label)`, e.g. `"11 left hand start"`."""
        start = self._window_start(seconds)
        return [(t, label) for t, label in self._markers if t >= start]

    def issue_spans(self, seconds: float) -> list[IssueSpan]:
        """Issue spans overlapping the latest `seconds`, including active ones."""
        start = self._window_start(seconds)
        return [s for s in self._spans if s.end is None or s.end >= start]

    def active_issues(self) -> list[tuple[str, str, str]]:
        """Currently active issues as `(key, severity, message)`, sorted by key."""
        if self._watchdog is None:
            return []
        return [
            (key, severity(key), message)
            for key, message in sorted(self._watchdog.active_issues.items())
        ]

    # ----- Connection ---------------------------------------------------------------

    def _search_eeg(self, now: float) -> None:
        """Try once to open the EEG stream; log why not, once per distinct reason."""
        self._next_eeg_search = now + self._settings["connect_retry_s"]
        config = self._cap_config
        try:
            stream = open_eeg(
                self._cap, self._settings["wait_s"], config.file, config.picker
            )
        except CapMismatch as exc:
            # Checked again every retry, quietly: the stream may be corrected.
            self._mismatch = True
            if str(exc) != self._last_search_error:
                self._last_search_error = str(exc)
                self._log_problems(exc.problems)
                self._log(
                    CONFIG_TARGET, "No data is processed until the stream matches."
                )
            return
        except ValueError as exc:
            self._mismatch = False
            if str(exc) != self._last_search_error:
                self._last_search_error = str(exc)
                self._log("stream", f"EEG stream not available: {exc}")
            return
        if self._mismatch:
            self._mismatch = False
            self._log(CONFIG_TARGET, "The stream now matches the cap file.")
        self._attach(stream)

    def _attach(self, stream):
        """Start a fresh pipeline for the validated channel list and sample rate."""
        self._stream = stream
        self._processor = self._make_processor(stream)
        self._watchdog = StreamWatchdog(
            stream.channel_names,
            stream.sampling_rate,
            WatchdogConfig(**self._settings["watchdog"]),
            self._thresholds,
            self._montage,
        )
        self._log(
            "stream",
            f"Connected to {self._cap['stream_name']!r}: "
            f"{len(stream.channel_names)} channels at {stream.sampling_rate:g} Hz.",
        )

    def _make_processor(self, stream) -> StreamProcessor:
        """Build the processor for an open stream from `session.yaml` `pipeline`."""
        config = ProcessorConfig(
            **self._settings["pipeline"], max_gap_s=self._thresholds.max_gap_s
        )
        return StreamProcessor(
            stream.channel_names,
            stream.sampling_rate,
            config,
            self._compute,
            self._montage,
        )

    def _connect_markers(self, now: float) -> None:
        """Open marker streams that have appeared. Absence is normal; log only opening."""
        wanted = [
            name
            for name in self._marker_names
            if name not in self._marker_inlets
            and now >= self._next_marker_try.get(name, 0.0)
        ]
        if not wanted:
            return
        for name, info in visible_markers(self._marker_resolver, wanted).items():
            try:
                inlet = open_marker_inlet(info, self._settings["wait_s"])
            except ValueError as exc:
                # Opening blocks; a stream that does not answer is retried later only.
                self._next_marker_try[name] = now + self._settings["connect_retry_s"]
                self._log("marker", f"Marker stream not usable: {exc}")
                continue
            self._marker_inlets[name] = inlet
            self._log("marker", f"Connected to marker stream {name!r}.")

    # ----- Processing ---------------------------------------------------------------

    def _pull_markers(self) -> None:
        """Keep and log markers that arrived since the last tick, from every stream."""
        for name, inlet in list(self._marker_inlets.items()):
            try:
                events = pull_markers(inlet)
            except (LostError, LSLTimeoutError):
                self._log("marker", f"Lost {name!r}. Waiting for it to return.")
                del self._marker_inlets[name]
                continue
            for timestamp, code in events:
                label = self._marker_label(code)
                self._markers.append((timestamp, label))
                self._log("marker", label)
                if code.strip():
                    self.capture.submit(timestamp, code, "", "lsl:" + name)

    def _pull_eeg(self) -> None:
        """Pull new samples, process them, and run the stall and quality checks."""
        if self._demo is None:
            samples, timestamps = pull_eeg(self._stream)
        else:
            samples, timestamps, marks = self._demo.pull()
            self._markers.extend(marks)
            for _, label in marks:
                self._log("marker", label)
        self._record(self._watchdog.check_stall(len(timestamps), pylsl.local_clock()))
        if len(timestamps) == 0:
            return
        if problem := self._chunk_problem(samples, timestamps):
            # A corrupt chunk is a stream problem: drop it and restart continuity.
            self._log("stream", f"Dropped {len(timestamps)} samples: {problem}")
            self.capture.mark_gap()
            self._processor.reset()
            self._last_pushed = None
            return
        # The display filters, Laplacian, pause and channel sorting must never
        # affect the samples saved to disk.
        self.capture.samples(samples, timestamps)
        windows = self._processor.push(samples, timestamps)
        self._last_pushed = float(timestamps[-1])
        if windows:
            self._frequencies = windows[-1].frequencies
        raw, _, raw_times = self._processor.recent_eeg(self._watchdog.window_s)
        self._record(self._watchdog.inspect_buffer(raw, raw_times))

    def _chunk_problem(self, samples: np.ndarray, timestamps: np.ndarray) -> str | None:
        """Describe why a chunk cannot be processed, or return `None` if it can."""
        if not np.all(np.isfinite(samples)) or not np.all(np.isfinite(timestamps)):
            return "NaN or infinite values."
        if np.any(np.diff(timestamps) <= 0):
            return "timestamps do not increase."
        if self._last_pushed is not None and timestamps[0] <= self._last_pushed:
            return "timestamps go back in time."
        return None

    def _record(self, events: list[HealthEvent]) -> None:
        """Log health events and keep their spans for shading."""
        for event in events:
            target, text = health_line_parts(event)
            self._log(target, text)
            if event.status == "started":
                span = IssueSpan(
                    event.key,
                    target,
                    severity(event.key),
                    event.timestamp - event.duration_s,
                    None,
                )
                self._spans.append(span)
                continue
            for span in self._spans:
                if span.key == event.key and span.end is None:
                    span.end = event.timestamp

    def _trim(self) -> None:
        """Forget markers and closed spans older than `pipeline.history_s`."""
        start = self._window_start(self._settings["pipeline"]["history_s"])
        self._markers = [m for m in self._markers if m[0] >= start]
        self._spans = [s for s in self._spans if s.end is None or s.end >= start]

    # ----- Helpers ------------------------------------------------------------------

    def _recent_history(self, seconds: float) -> list[tuple[float, dict[str, Any]]]:
        """History entries of the latest `seconds`, or `[]` before the first frame."""
        if self._processor is None or self._frequencies is None:
            return []
        history = self._processor.history
        if not history:
            return []
        start = history[-1][0] - seconds
        return [entry for entry in history if entry[0] >= start]

    def _span_frames(self, span_s: float, offset_s: float) -> list[dict] | None:
        """Values of the frames whose windows lie in a span of `span_s` ending
        `offset_s` before the newest window's end, oldest first, or `None` while
        those frames do not all exist. See `band_power_frames`."""
        window_s = self._settings["pipeline"]["window_s"]
        step_s = self._settings["pipeline"]["step_s"]
        if span_s < window_s or offset_s < 0:
            raise ValueError(
                f"Expected span_s >= {window_s} s and offset_s >= 0, "
                f"received span_s={span_s}, offset_s={offset_s}."
            )
        # Half a step of tolerance on both ends: frame times are sums of floats (and
        # dejittered live), so a frame exactly on a bound can sit a hair outside it.
        tolerance = step_s / 2
        entries = self._recent_history(offset_s + span_s + tolerance)
        if not entries:
            return None
        newest = entries[-1][0]
        start = newest - offset_s - span_s + window_s - tolerance
        end = newest - offset_s + tolerance
        frames = [values for t, values in entries if start <= t <= end]
        if len(frames) < round((span_s - window_s) / step_s) + 1:
            return None
        return frames

    def _window_start(self, seconds: float) -> float:
        """Local LSL time `seconds` before the newest sample (or now, if none)."""
        latest = (
            self._last_pushed if self._last_pushed is not None else pylsl.local_clock()
        )
        return latest - seconds

    def _marker_label(self, code: str) -> str:
        """Code plus its description from `markers.yaml`, e.g. `"11 left hand start"`."""
        description = self._marker_codes.get(code)
        return f"{code} {description}" if description else code

    def _log_problems(self, problems) -> None:
        """Write each configuration problem as its lines, for the experimenter."""
        for problem in problems:
            for line in problem.lines():
                self._log(CONFIG_TARGET, line)

    def _log(self, target: str, text: str) -> None:
        """Write one line to the log file and the in-memory recent lines."""
        line = format_line(datetime.now(), target, text)
        try:
            append_lines(self._log_path, [line])
        except OSError as exc:
            # The destination may be full. Keep the in-memory warning visible.
            line += f" (Log write failed: {exc})"
        self._log_lines.append(line)
        self._log_count += 1
