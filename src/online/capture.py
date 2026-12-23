"""Capture the unfiltered input and align events on the same LSL clock."""

from pathlib import Path

import numpy as np
import pylsl

from online.recording import Recording

# Keep polling after Stop to cover a key press immediately before the click.
FINAL_WAIT_S = 2.0


class Capture:
    """One recording at a time. Called only on the Qt thread by MonitorSession."""

    def __init__(self, log, max_gap_s):
        self._log = log
        self._max_gap_s = max_gap_s
        self._incomplete = False
        self._writer = None
        self._start = None
        self._stop = None
        self._last = None
        self.last_folder = None
        self.message = None

    @property
    def active(self):
        return self._writer is not None

    @property
    def finishing(self):
        return self.active and self._stop is not None

    @property
    def counts(self):
        """Saved samples per channel and submitted events, for the recording bar."""
        return (
            (self._writer.sample_count, self._writer.marker_count)
            if self.active
            else (0, 0)
        )

    def start(self, parent, names, status, simulated):
        """Create a new file set only when samples have started arriving."""
        if self.active or status.state != "running" or status.latest_time is None:
            return
        self._start = pylsl.local_clock()
        self._stop = self._last = None
        self._incomplete = False
        self.message = None
        self.last_folder = None
        try:
            self._writer = Recording(
                Path(parent),
                names,
                status.sampling_rate,
                self._start,
                simulated=simulated,
                stream_name=status.stream_name,
            )
        except (OSError, ValueError) as exc:
            self._fail(exc)
            return
        self.last_folder = self._writer.folder
        self._log("record", f"Recording started in {self.last_folder.name}.")

    def submit(self, timestamp, label, wall_time, source):
        """Keep the supplied timestamp unchanged, including while EEG is in flight."""
        if not self.active or timestamp < self._start:
            return False
        if self.finishing and timestamp > self._stop:
            return False
        try:
            self._writer.add_marker(timestamp, label, wall_time, source)
            return True
        except (OSError, ValueError) as exc:
            self._fail(exc)
            return False

    def samples(self, samples, stamps):
        """Append raw µV values and local LSL seconds from the same validated chunk."""
        if not self.active or not len(stamps):
            return
        reached = self.finishing and stamps[-1] >= self._stop
        if reached:
            # Include the first sample covering Stop, not the rest of a late chunk.
            n = int(np.searchsorted(stamps, self._stop)) + 1
            samples, stamps = samples[:n], stamps[:n]
        previous = self._start if self._last is None else self._last
        first = np.searchsorted(stamps, self._start)
        if first < len(stamps) and (
            stamps[first] - previous > self._max_gap_s
            or np.any(np.diff(stamps[first:]) > self._max_gap_s)
        ):
            self.mark_gap()
        try:
            self._writer.add_samples(samples, stamps)
            if first < len(stamps):
                self._last = float(stamps[-1])
        except (OSError, ValueError) as exc:
            self._fail(exc)
            return
        if reached:
            self.finish()

    def mark_gap(self):
        if self.active and not self._incomplete:
            self._incomplete = True
            self._log(
                "record", "Gap in the recording. Check the per-sample timestamps."
            )

    def request_stop(self):
        """Stop accepting new marks, allowing the inlet to drain through this time."""
        if self.active and not self.finishing:
            self._stop = pylsl.local_clock()
            if self._last is not None and self._last >= self._stop:
                self.finish()

    def poll(self):
        """End the wait even if the device stopped sending altogether."""
        if self.finishing and pylsl.local_clock() - self._stop >= FINAL_WAIT_S:
            self.finish(interrupted=True)

    def finish(self, *, interrupted=False):
        """Close the file set once and report any missing samples or markers."""
        if not self.active:
            return
        writer, self._writer = self._writer, None
        try:
            writer.close()
        except (OSError, ValueError) as exc:
            self._fail(exc)
            return
        self.message = (
            "incomplete"
            if interrupted
            or self._incomplete
            or writer.unmatched_count
            or not writer.sample_count
            else "saved",
            writer.sample_count,
            writer.marker_count,
            writer.unmatched_count,
        )
        self._log(
            "record",
            f"{self.message[0].capitalize()}: {writer.folder.name}. "
            f"{writer.sample_count} samples, {writer.marker_count} markers "
            f"({writer.unmatched_count} unmatched).",
        )

    def _fail(self, exc):
        """Keep monitoring after a write fails. Never report a partial file as saved."""
        writer, self._writer = self._writer, None
        if writer is not None:
            try:
                writer.close()
            except (OSError, ValueError):
                pass
        self.message = ("error", str(exc))
        self._log(
            "record", f"Recording failed. Check the destination and free space. {exc}"
        )
