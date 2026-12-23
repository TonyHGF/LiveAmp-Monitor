"""Work around DLL clashes between Anaconda's Python and pip-installed Qt."""

import ctypes
import os
import sys
from pathlib import Path


def load_system_icu():
    """Load Windows' own ICU library before Qt is imported.

    Anaconda's Python searches its `Library\\bin` folder first, which holds a
    different ICU build. PySide6's `Qt6Core.dll` imports `icuuc.dll` and needs the
    Windows one (unversioned functions such as `ucnv_open`); with Anaconda's, import
    fails with "The specified procedure could not be found". Once the Windows ICU is
    loaded, `icuuc.dll` resolves to it. Call this once, before any PySide6 import.
    Does nothing on other systems or if Windows has no ICU.
    """
    if sys.platform != "win32":
        return
    path = Path(os.environ.get("SystemRoot", "C:/Windows"), "System32", "icuuc.dll")
    if path.is_file():
        ctypes.WinDLL(str(path))
