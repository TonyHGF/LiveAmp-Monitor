"""Local (nearest-neighbor) surface Laplacian: each electrode minus its neighbors' mean.

A fixed linear combination of channels at the same instant, so it is causal and
stateless, and it commutes with the causal band-pass: applying it before or after
filtering gives the same result. Used downstream of the recording, for display and
analysis only; recordings stay raw.
"""

import numpy as np

from tools.ten_ten import ALL_NAMES, direct_neighbors


def laplacian_neighbors(channel_names, min_neighbors):
    """Find each channel's Laplacian neighbors on the 10-10 grid.

    A channel's candidates are its direct grid neighbors (`ten_ten.direct_neighbors`:
    next in its row on each side, same column in the rows in front and behind).
    Those on the cap are its neighbors if there are at least `min_neighbors` of them;
    otherwise it gets none and is shown raw in Lap mode. Never fails for a layout.
    Called once per session, before any window is processed.

    Args:
        channel_names: The cap's 10-10 names; the only candidates.
        min_neighbors: Fewest neighbors that still make a Laplacian; at least 1.

    Returns:
        Channel name to its neighbor names (front, back, left, right, those present),
        or to `()` for a channel shown raw.
    """
    if min_neighbors < 1:
        raise ValueError(f"Expected `min_neighbors` >= 1, received {min_neighbors}.")
    if unknown := [name for name in channel_names if name not in ALL_NAMES]:
        raise ValueError(f"Expected 10-10 names, received {unknown}.")
    neighbors = {}
    for name in channel_names:
        present = tuple(n for n in direct_neighbors(name) if n in channel_names)
        neighbors[name] = present if len(present) >= min_neighbors else ()
    return neighbors


def laplacian(samples, channel_names, neighbors):
    """Subtract from each channel the mean of its neighbors.

    Causal and stateless: each output sample uses only the input samples at the same
    instant. Called on a window or on a span of the monitor's EEG buffer.

    Args:
        samples: EEG `(C, T)` in µV, raw or filtered; the result keeps that state.
        channel_names: Channel names in row order, length `C`.
        neighbors: Channel name to neighbor names, from `laplacian_neighbors`. Must
            cover every channel, and every neighbor must be in `channel_names`. A
            channel with no neighbors is passed through unchanged (shown raw).

    Returns:
        Laplacian EEG `(C, T)` in µV, same channel order. `samples` is not modified.
    """
    samples = np.asarray(samples, dtype=float)
    names = list(channel_names)
    if samples.ndim != 2 or samples.shape[0] != len(names):
        raise ValueError(
            f"Expected `samples` of shape ({len(names)}, T), received {samples.shape}."
        )
    weights = np.eye(len(names))
    for row, name in enumerate(names):
        if name not in neighbors:
            raise ValueError(f"Expected neighbors of {name}, received none.")
        if unknown := [n for n in neighbors[name] if n not in names]:
            raise ValueError(f"Expected neighbors among {names}, received {unknown}.")
        for other in neighbors[name]:
            weights[row, names.index(other)] = -1.0 / len(neighbors[name])
    return weights @ samples
