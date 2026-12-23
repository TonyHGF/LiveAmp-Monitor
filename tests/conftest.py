"""Portable fixtures with synthetic streams only."""

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tools.windows_dlls import load_system_icu

load_system_icu()
from online.application import example  # noqa: E402

LAYOUT_16 = (
    "Fpz", "FC3", "FCz", "C1", "C5", "C3", "CP3", "P3",
    "FC4", "Cz", "C2", "CPz", "C6", "C4", "CP4", "P4",
)


@pytest.fixture
def cap():
    return example()
