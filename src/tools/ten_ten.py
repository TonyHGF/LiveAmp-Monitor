"""Electrode names and 2D head positions of the 10-10 system.

Positions follow the same convention as `positions` in `bp_liveamp.yaml`: the head
seen from above, nose at `(0, 1)`, and an azimuthal equidistant projection in which
the 10-20 outer ring (Fpz, T7, Oz; 72° from Cz) lies at radius 0.8 and the ring
below it (T9, Iz; 90° from Cz) at radius 1.

Model: electrodes on a unit sphere. Each row (Fp ... O) has its midline electrode
`k * 18°` from Cz (10 % of the 180° nasion-inion arc per row) and its outer
electrode on the 72° ring, 18° of azimuth per row. Electrodes in between split the
great circle from midline to ring into four equal parts (Jurcak et al. 2007,
NeuroImage 34, 1600-1611, describe the same proportional construction).
"""

import math

# Row prefix to row index k: + toward the nose, - toward the inion.
ROWS = {"Fp": 4, "AF": 3, "F": 2, "FC": 1, "C": 0, "CP": -1, "P": -2, "PO": -3, "O": -4}
# The temporal names of the outer columns: FT7 is row FC, column 7.
TEMPORAL_ROWS = {"FT": "FC", "T": "C", "TP": "CP"}
# Electrodes offered, row by row, front to back.
NAMES = (
    ("Fp1", "Fpz", "Fp2"),
    ("AF7", "AF3", "AFz", "AF4", "AF8"),
    ("F9", "F7", "F5", "F3", "F1", "Fz", "F2", "F4", "F6", "F8", "F10"),
    ("FT9", "FT7", "FC5", "FC3", "FC1", "FCz", "FC2", "FC4", "FC6", "FT8", "FT10"),
    ("T9", "T7", "C5", "C3", "C1", "Cz", "C2", "C4", "C6", "T8", "T10"),
    ("TP9", "TP7", "CP5", "CP3", "CP1", "CPz", "CP2", "CP4", "CP6", "TP8", "TP10"),
    ("P9", "P7", "P5", "P3", "P1", "Pz", "P2", "P4", "P6", "P8", "P10"),
    ("PO7", "PO3", "POz", "PO4", "PO8"),
    ("O1", "Oz", "O2"),
    ("Iz",),
)
ALL_NAMES = tuple(name for row in NAMES for name in row)

ROW_STEP_DEG = 18.0
RING_DEG = 72.0  # outer 10-20 ring
BELOW_RING_DEG = 90.0  # T9, Iz, ...
RING_COLUMN = 4  # column of the ring in most rows (7/8)
RING_ROW_OFFSET = 5  # the nose (azimuth 90°) is one row step in front of Fp
RADIUS_PER_DEG = 0.8 / RING_DEG


def grid_position(name):
    """Return `(row k, signed column)` of a 10-10 name, e.g. `C3` -> `(0, -2)`.

    Columns: z -> 0, odd n -> -(n + 1) / 2 (left), even n -> n / 2 (right). Raises
    `ValueError` for a name that is not offered.
    """
    if name not in ALL_NAMES:
        raise ValueError(f"Expected a 10-10 electrode name, received {name!r}.")
    if name == "Iz":
        return -5, 0
    prefix = name.rstrip("0123456789z")
    suffix = name[len(prefix) :]
    prefix = TEMPORAL_ROWS.get(prefix, prefix)
    if suffix == "z":
        return ROWS[prefix], 0
    number = int(suffix)
    column = (number + 1) // 2 if number % 2 else number // 2
    # Fp and O have only 1, z, 2, which already sit on the ring.
    if prefix in ("Fp", "O"):
        column = RING_COLUMN
    return ROWS[prefix], -column if number % 2 else column


def head_position(name):
    """Return `(x, y)` of a 10-10 electrode on the unit head (nose at `(0, 1)`)."""
    row, column = grid_position(name)
    if row == -5:  # Iz, below Oz
        return _project(BELOW_RING_DEG, 270.0)
    midline = _unit_vector(abs(row) * ROW_STEP_DEG, 90.0 if row >= 0 else 270.0)
    if column == 0:
        return _to_xy(midline)
    side = math.copysign(1, column)
    # Azimuth of this row on the ring, measured from the right ear (+x) toward the nose.
    # Fp1 at 108°, T7 at 180°, O1 at 252°: one row step per 18°.
    ring_az = 90.0 + (RING_ROW_OFFSET - row) * ROW_STEP_DEG
    azimuth = ring_az if side < 0 else 180.0 - ring_az
    if abs(column) > RING_COLUMN:
        return _project(BELOW_RING_DEG, azimuth)
    ring = _unit_vector(RING_DEG, azimuth)
    return _to_xy(_slerp(midline, ring, abs(column) / RING_COLUMN))


def _unit_vector(polar_deg, azimuth_deg):
    polar, azimuth = math.radians(polar_deg), math.radians(azimuth_deg)
    return (
        math.sin(polar) * math.cos(azimuth),
        math.sin(polar) * math.sin(azimuth),
        math.cos(polar),
    )


def _slerp(a, b, t):
    """Point a fraction `t` along the great circle from `a` to `b`."""
    angle = math.acos(max(-1.0, min(1.0, sum(p * q for p, q in zip(a, b)))))
    if angle == 0:
        return a
    wa = math.sin((1 - t) * angle) / math.sin(angle)
    wb = math.sin(t * angle) / math.sin(angle)
    return tuple(wa * p + wb * q for p, q in zip(a, b))


def _to_xy(vector):
    x, y, z = vector
    polar = math.degrees(math.acos(max(-1.0, min(1.0, z))))
    return _project(polar, math.degrees(math.atan2(y, x)))


def _project(polar_deg, azimuth_deg):
    radius = polar_deg * RADIUS_PER_DEG
    azimuth = math.radians(azimuth_deg)
    return (round(radius * math.cos(azimuth), 3), round(radius * math.sin(azimuth), 3))


def direct_neighbors(name):
    """Return the direct grid neighbors of a 10-10 position, among all offered names.

    Direct neighbors are the next offered position on each side in the same row, and
    the position with the same column in the row in front and in the row behind. In the
    sparse rows (Fp, AF, PO, O) the next position in the row may be more than one
    column away: Fp1, Fpz and Fp2 are neighbors. Used for the local Laplacian.

    Args:
        name: A 10-10 name from `ALL_NAMES`.

    Returns:
        Neighbor names, at most four: in front, behind, left, right (those that exist).
    """
    row, column = grid_position(name)
    grid = _grid()
    in_row = sorted(c for (r, c) in grid if r == row)
    index = in_row.index(column)
    sides = [in_row[i] for i in (index - 1, index + 1) if 0 <= i < len(in_row)]
    cells = [(row + 1, column), (row - 1, column)] + [(row, c) for c in sides]
    return tuple(grid[cell] for cell in cells if cell in grid)


def adjacent_pairs(names):
    """Return pairs of electrodes in `names` that touch on the grid, diagonals included.

    Used by the gel-bridge check (W5): gel can join any two electrodes next to each
    other. A pair is direct neighbors (see `direct_neighbors`) or one row and one column
    apart.

    Args:
        names: 10-10 names of the cap's electrodes, each in `ALL_NAMES`.

    Returns:
        `(a, b)` tuples with `a` before `b` in `names`, each pair once.
    """
    names = list(names)
    positions = {name: grid_position(name) for name in names}
    pairs = []
    for i, a in enumerate(names):
        (row_a, col_a) = positions[a]
        for b in names[i + 1 :]:
            (row_b, col_b) = positions[b]
            diagonal = abs(row_a - row_b) == 1 and abs(col_a - col_b) == 1
            if diagonal or b in direct_neighbors(a):
                pairs.append((a, b))
    return pairs


def scalp_order(names):
    """Return `names` sorted front to back, then left to right, for display."""
    return sorted(
        names, key=lambda name: (-grid_position(name)[0], grid_position(name)[1])
    )


def mirror_name(name):
    """Return the electrode mirrored across the midline (`C3` -> `C4`), or `name`
    itself for a midline electrode."""
    row, column = grid_position(name)
    return _grid().get((row, -column), name)


def _grid():
    """Every offered position, `(row, column)` to name."""
    return {grid_position(name): name for name in ALL_NAMES}
