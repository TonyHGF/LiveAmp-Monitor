"""Exercise the packaged interpreter in isolation, without an EEG device or display."""

import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.pop("PYLSL_LIB", None)
os.environ.pop("QT_PLUGIN_PATH", None)
os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
os.environ["PYQTGRAPH_QT_LIB"] = "PySide6"

import numpy as np
import pylsl
import yaml
from scipy import interpolate, signal
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication
import pyqtgraph as pg

root = Path(sys.executable).resolve().parent
assert all(Path(p).resolve().is_relative_to(root) for p in sys.path)
assert (root / "pythonw.exe").is_file()
assert (root / "Lib/site-packages/PySide6/plugins/platforms/qwindows.dll").is_file()
assert (root / "Lib/site-packages/pylsl/lib/lsl.dll").is_file()
assert pylsl.library_version() == 118
assert yaml.safe_load("rate: 250")["rate"] == 250
assert interpolate.interp1d([0, 1], [1, 3])(0.5) == 2
x = np.sin(np.arange(250) * 2 * np.pi * 10 / 250)
freqs, psd = signal.periodogram(x, 250)
assert freqs[np.argmax(psd)] == 10
app = QApplication([])
chart = pg.PlotWidget()
chart.plot(freqs, psd)
chart.resize(640, 320)
chart.show()
app.processEvents()
assert not chart.grab().isNull()
assert any(Path(p).resolve().is_relative_to(root) for p in QCoreApplication.libraryPaths())
chart.close()
print("Runtime check passed:", sys.version.split()[0], "liblsl", pylsl.library_version())
