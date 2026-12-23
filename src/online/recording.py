"""Incremental BrainVision recording on the local LSL clock, called by the UI thread."""

import csv
import re
from array import array
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import datetime
from itertools import count
from pathlib import Path

import numpy as np

CSV_FIELDS = (
    "lsl_time",
    "wall_time",
    "code",
    "description",
    "eeg_sample_position",
    "source",
    "status",
    "sample_lsl_time",
    "sample_delay_ms",
)


def _new_folder(parent, simulated):
    """Reserve a unique directory even when several sessions start in one second."""
    parent.mkdir(parents=True, exist_ok=True)
    stem = ("SIMULATED_" if simulated else "") + datetime.now().strftime(
        "%Y-%m-%d_%H-%M-%S"
    )
    for n in count(1):
        folder = parent / (stem if n == 1 else f"{stem}_{n:02d}")
        try:
            folder.mkdir()
        except FileExistsError:
            continue
        return folder


def _bv_text(text):
    """BrainVision text fields occupy one line and encode commas as backslash-one."""
    return " ".join(text.splitlines()).replace(",", r"\1")


@dataclass
class _Event:
    timestamp: float
    label: str
    wall_time: str
    source: str
    position: int | None = None
    sample_time: float | None = None

    @property
    def code(self):
        match = re.fullmatch(r"(?:S\s*)?([0-9]+)", self.label.strip())
        return match.group(1) if match else ""

    def row(self, closing):
        status = "unmatched" if closing else "pending"
        return (
            repr(self.timestamp),
            self.wall_time,
            self.code,
            self.label,
            self.position,
            self.source,
            "aligned" if self.position is not None else status,
            self.sample_time,
            None
            if self.sample_time is None
            else (self.sample_time - self.timestamp) * 1000,
        )

    def marker(self, number):
        field = (
            f"Stimulus,S {self.code}"
            if self.code
            else f"Comment,{_bv_text(self.label)}"
        )
        return f"Mk{number}={field},{self.position},1,0\n"


class Recording:
    """Save unfiltered time-major EEG and align events to measured sample times.

    Only timestamps and event metadata stay in memory. Markers are ordered by
    their source times, retaining submission order for simultaneous markers.
    """

    def __init__(
        self,
        parent: Path,
        names: tuple[str, ...],
        rate: float,
        start_time: float,
        *,
        simulated: bool = False,
        stream_name: str = "",
    ):
        """Start a fresh recording at local LSL time `start_time` in seconds."""
        if (
            not names
            or len(set(names)) != len(names)
            or any(not n.strip() for n in names)
        ):
            raise ValueError("Provide distinct, nonempty electrode names.")
        if not np.isfinite(rate) or rate <= 0 or not np.isfinite(start_time):
            raise ValueError(
                "Expected a positive sampling rate and finite LSL start time."
            )
        self._names = tuple(names)
        self._start = float(start_time)
        self._times = array("d")
        self._events: list[_Event] = []
        self._aligned = 0
        self._closed = False
        self.folder = _new_folder(Path(parent), simulated)
        self.path = self.folder / (self.folder.name + ".vhdr")
        self._write_headers(rate, simulated, stream_name)

    @property
    def sample_count(self):
        """Number of complete time points on disk, per channel."""
        return len(self._times)

    @property
    def marker_count(self):
        """All submitted events in the recording, including pending ones."""
        return len(self._events)

    @property
    def unmatched_count(self):
        """Events awaiting a sample, or permanently unmatched after close."""
        return self.marker_count - self._aligned

    def _write_headers(self, rate, simulated, stream_name):
        data = self.path.with_suffix(".eeg")
        markers = self.path.with_suffix(".vmrk")
        data.touch(exist_ok=False)
        self.path.with_suffix(".timestamps").touch(exist_ok=False)
        common = ["[Common Infos]", "Codepage=UTF-8", f"DataFile={data.name}"]
        header = [
            "Brain Vision Data Exchange Header File Version 1.0",
            *common,
            f"MarkerFile={markers.name}",
            "DataFormat=BINARY",
            "DataOrientation=MULTIPLEXED",
            f"NumberOfChannels={len(self._names)}",
            f"SamplingInterval={1e6 / rate}",
            "[Binary Infos]",
            "BinaryFormat=IEEE_FLOAT_32",
            "[Channel Infos]",
            *(f"Ch{i}={_bv_text(name)},,1,µV" for i, name in enumerate(self._names, 1)),
            "[Comment]",
            "Source: SIMULATED" if simulated else "Source: LSL",
            f"Stream: {' '.join(stream_name.splitlines())}",
            f"LSL start time (s): {self._start!r}",
        ]
        self.path.write_text("\n".join(header) + "\n", encoding="utf-8")
        with markers.open("x", encoding="utf-8", newline="") as f:
            f.write("Brain Vision Data Exchange Marker File, Version 1.0\n")
            f.write("\n".join(common) + "\n[Marker Infos]\nMk1=New Segment,,1,1,0\n")
            self._marker_offsets = [f.tell()]
        with self.path.with_suffix(".csv").open("x", encoding="utf-8", newline="") as f:
            csv.writer(f).writerow(CSV_FIELDS)
            self._csv_offsets = [f.tell()]

    def add_samples(self, samples, timestamps):
        """Append raw µV (time, channel) and increasing local LSL seconds (time,).

        A chunk can include buffered samples from before Start. Reject malformed
        chunks as a whole. Never invent samples to fill a gap in the clock.
        """
        self._ensure_open()
        times = np.asarray(timestamps, dtype="<f8")
        data = np.asarray(samples, dtype="<f4", order="C")
        if times.shape == (0,) and data.size == 0:
            return
        if times.ndim != 1 or data.shape != (len(times), len(self._names)):
            raise ValueError(
                "Expected one timestamp and all EEG channels for each sample."
            )
        if not np.isfinite(times).all() or not np.isfinite(data).all():
            raise ValueError("EEG samples and timestamps must be finite.")
        if np.any(np.diff(times) <= 0):
            raise ValueError("EEG timestamps must strictly increase within each chunk.")
        first = times.searchsorted(self._start)
        if first == len(times):
            return
        times = times[first:]
        if self._times and times[0] <= self._times[-1]:
            raise ValueError("EEG timestamps must strictly increase across chunks.")
        self._append_chunk(data[first:], times)
        self._times.extend(times)
        if self.unmatched_count and self._events[self._aligned].timestamp <= times[-1]:
            self._sync_events(self._aligned)

    def _append_chunk(self, data, times):
        """Roll back both files to the preceding complete chunk on a write error."""
        with (
            self.path.with_suffix(".eeg").open("ab") as eeg,
            self.path.with_suffix(".timestamps").open("ab") as stamps,
        ):
            offsets = eeg.tell(), stamps.tell()
            try:
                eeg.write(data.tobytes())
                stamps.write(times.tobytes())
                eeg.flush()
                stamps.flush()
            except OSError:
                eeg.truncate(offsets[0])
                stamps.truncate(offsets[1])
                raise

    def add_marker(
        self, timestamp: float, label: str, wall_time: str, source: str = "manual"
    ):
        """Persist an event at the caller's captured LSL time, even before EEG arrives."""
        self._ensure_open()
        if not np.isfinite(timestamp):
            raise ValueError("Marker time must be finite.")
        if timestamp < self._start:
            return
        if not label.strip():
            raise ValueError("A marker label cannot be empty.")
        event = _Event(float(timestamp), label, wall_time, source)
        index = bisect_right(self._events, timestamp, key=lambda item: item.timestamp)
        self._events.insert(index, event)
        self._sync_events(index)

    def _sync_events(self, first):
        """Append in the common case and update only pending or reordered rows."""
        for event in self._events[first:]:
            if event.position is not None:
                continue
            if not self._times or event.timestamp > self._times[-1]:
                break
            # Real timestamps account for network delays, gaps and late markers.
            event.position = bisect_left(self._times, event.timestamp) + 1
            event.sample_time = self._times[event.position - 1]
            self._aligned += 1
        self._write_csv(first)
        if first < self._aligned:
            with self.path.with_suffix(".vmrk").open(
                "r+", encoding="utf-8", newline=""
            ) as f:
                f.seek(self._marker_offsets[first])
                del self._marker_offsets[first + 1 :]
                for i in range(first, self._aligned):
                    f.write(self._events[i].marker(i + 2))  # Mk1 is New Segment.
                    self._marker_offsets.append(f.tell())
                f.truncate()

    def _write_csv(self, first):
        with self.path.with_suffix(".csv").open(
            "r+", encoding="utf-8", newline=""
        ) as f:
            f.seek(self._csv_offsets[first])
            del self._csv_offsets[first + 1 :]
            writer = csv.writer(f)
            for event in self._events[first:]:
                writer.writerow(event.row(self._closed))
                self._csv_offsets.append(f.tell())
            f.truncate()

    def _ensure_open(self):
        if self._closed:
            raise RuntimeError("This recording has already been closed.")

    def close(self):
        """Finish once. Late markers remain in CSV without a fabricated sample."""
        if self._closed:
            return
        self._closed = True
        if self.unmatched_count:
            self._write_csv(self._aligned)
