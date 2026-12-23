"""In-memory EEG and markers for previewing the monitor without equipment."""

import numpy as np
import pylsl

from tools.ten_ten import head_position


class DemoSource:
    """Synthesize 250 Hz signals in µV. No LSL outlet or network discovery."""

    sampling_rate = 250.0

    def __init__(self, names):
        self.channel_names = tuple(names)
        self._rng = np.random.default_rng(74)
        self._phase = self._rng.uniform(0, 2 * np.pi, len(names))
        self._x = np.array([head_position(name)[0] for name in names])
        self._start = pylsl.local_clock() - 10.0
        self._next = 0

    def pull(self):
        """Return time-major samples, LSL seconds, and alternating cue markers."""
        rate = self.sampling_rate
        end = int((pylsl.local_clock() - self._start) * rate)
        # Bound the backlog when the computer wakes from sleep.
        start = max(self._next, end - int(12 * rate))
        self._next = end
        t = np.arange(start, end)[:, None] / rate
        phase = self._phase
        wave = 2 * np.pi * t
        envelope = 5 + 3 * np.tanh(4 * self._x) * np.sin(wave / 10)
        samples = envelope * np.sin(wave * 10 + phase)
        samples += (2.5 + 1.5 * np.cos(wave / 6 + phase)) * np.cos(wave * 21)
        samples += 2 * np.sin(wave * 4 + phase) + self._rng.normal(0, 3, samples.shape)
        step = int(rate * 5)
        marks = [
            (self._start + i / rate, "Cue A" if i // step % 2 == 0 else "Cue B")
            for i in range(start + (-start) % step, end, step)
        ]
        return samples, self._start + t[:, 0], marks
