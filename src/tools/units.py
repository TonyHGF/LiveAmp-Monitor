"""Convert power between decibels and linear units for display."""

import numpy as np

DB_PER_DECADE = 10.0


def db_to_power(db):
    """Turn power in dB re 1 µV² into µV².

    Args:
        db: Power in dB relative to 1 µV², any shape.

    Returns:
        Power in µV², same shape: `10 ** (db / 10)`.
    """
    return np.power(10.0, np.asarray(db, dtype=float) / DB_PER_DECADE)
