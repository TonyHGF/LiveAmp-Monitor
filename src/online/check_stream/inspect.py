"""Stateless EEG signal-quality inspection for startup and runtime checks."""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from scipy.signal import periodogram

from tools.ten_ten import adjacent_pairs

MIN_INSPECT_SAMPLES = 2


@dataclass(frozen=True)
class QualityThresholds:
    """Thresholds separating hard stream errors (E1-E5) from warnings (W1-W6).

    Loaded from `configs/session.yaml` (`QualityThresholds(**cfg["stream_check"])`).

    Attributes:
        required_channels: Channel names that must be present in `channel_names` (E4).
        rate_tolerance: Maximum allowed relative error between effective and nominal
            sampling rate (E2).
        min_global_std_uv: Minimum demeaned channel std in µV; if every channel falls
            below this, flags dead stream or wrong physical units (E5).
        saturation_std_uv: Demeaned channel std in µV treated as rail/saturation (E5).
        saturated_fraction_limit: Fraction of channels above `saturation_std_uv` that
            flags REF/GND detachment (E5).
        line_band_hz: `(low, high)` Hz window around mains frequency (W1).
        eeg_band_hz: `(low, high)` Hz reference EEG band for line-noise ratio (W1).
        max_line_to_eeg_ratio: Maximum ratio of line-band power to EEG-band power before
            warning of high electrode impedance / poor contact (W1).
        max_dc_offset_uv: Maximum absolute mean voltage in µV before DC warning (W2).
        flat_std_uv: Minimum single-channel std in µV before flat-channel warning (W3).
        noisy_std_uv: Maximum single-channel std in µV before noisy-channel warning (W4).
        bridge_diff_std_uv: Minimum std of pairwise difference in µV between
            electrodes that touch on the 10-10 grid (`ten_ten.adjacent_pairs`, diagonals
            included) before warning of a conductive-gel bridge (W5).
        max_gap_s: Maximum adjacent timestamp delta in seconds before packet-loss
            gap warning (W6).
    """

    required_channels: tuple[str, ...]
    rate_tolerance: float
    min_global_std_uv: float
    saturation_std_uv: float
    saturated_fraction_limit: float
    line_band_hz: tuple[float, float]
    eeg_band_hz: tuple[float, float]
    max_line_to_eeg_ratio: float
    max_dc_offset_uv: float
    flat_std_uv: float
    noisy_std_uv: float
    bridge_diff_std_uv: float
    max_gap_s: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "required_channels", tuple(self.required_channels))
        object.__setattr__(self, "line_band_hz", tuple(self.line_band_hz))
        object.__setattr__(self, "eeg_band_hz", tuple(self.eeg_band_hz))


@dataclass(frozen=True)
class QualityIssue:
    """One structured signal-quality error or warning with a stable deduplication key.

    Attributes:
        code: Stable check identifier (e.g., `"W1_line_noise"`, `"W4_noisy"`).
        target: Affected channel (`"C3"`), neighbor pair (`"C3-Cz"`), or `"stream"`.
        message: Human-readable explanation including measured value and threshold.
    """

    code: str
    target: str
    message: str

    @property
    def key(self) -> str:
        """Stable identifier `code:target` independent of fluctuating signal numbers."""
        return f"{self.code}:{self.target}"


@dataclass(frozen=True)
class StreamReport:
    """Summary metrics and non-fatal warnings from a strict EEG quality check.

    Attributes:
        n_samples: Number of samples inspected.
        duration_s: Timestamp span `timestamps[-1] - timestamps[0]` in seconds.
        effective_sampling_rate: Empirical rate `(n_samples - 1) / duration_s` in Hz.
        max_gap_s: Largest step between consecutive sample timestamps, in seconds.
        dc_offset_uv: Per-channel mean voltage (DC electrode offset) in µV.
        std_uv: Per-channel demeaned standard deviation in µV.
        warnings: Structured warning items (W1-W6), empty when clean.
    """

    n_samples: int
    duration_s: float
    effective_sampling_rate: float
    max_gap_s: float
    dc_offset_uv: dict[str, float]
    std_uv: dict[str, float]
    warnings: tuple[QualityIssue, ...]


def inspect_eeg_quality(
    samples: np.ndarray,
    timestamps: np.ndarray,
    channel_names: Sequence[str],
    sampling_rate: float,
    thresholds: QualityThresholds,
    montage: dict[str, tuple[float, float]] | None = None,
) -> StreamReport:
    """Run strict startup checks: raise `ValueError` on E1-E5 and report W1-W6.

    Causal and stateless: inspects only `(samples, timestamps)` without mutating inputs.
    Called by `check_stream` before session launch and by offline stream-validation tests.

    Args:
        samples: Raw EEG, shape `(T, C)` (samples, channels), in µV, DC offsets included.
        timestamps: Local LSL sample timestamps, shape `(T,)`, in seconds.
        channel_names: Unique channel names in channel order, length `C`.
        sampling_rate: Nominal sampling rate in Hz; must be positive.
        thresholds: Error and warning thresholds loaded from config (`QualityThresholds`).
        montage: Optional mapping from channel name to `(x, y)` unit-head coordinates.

    Returns:
        `StreamReport` summarizing empirical rate, per-channel offsets/stds, and warnings.
    """
    names = _validate_structure(
        samples, timestamps, channel_names, sampling_rate, montage, thresholds
    )
    span_s, effective_rate, max_gap_s, timing_errors = _check_timing(
        samples, timestamps, sampling_rate, thresholds
    )
    if timing_errors:
        raise ValueError(timing_errors[0].message)

    dc_means = samples.mean(axis=0)
    centered = samples - dc_means
    stds = centered.std(axis=0)
    if amp_errors := _check_global_amplitude(stds, thresholds):
        raise ValueError(amp_errors[0].message)

    warnings = _gather_warnings(
        centered, dc_means, stds, names, sampling_rate, max_gap_s, montage, thresholds
    )
    return StreamReport(
        n_samples=samples.shape[0],
        duration_s=span_s,
        effective_sampling_rate=effective_rate,
        max_gap_s=max_gap_s,
        dc_offset_uv={name: float(dc_means[i]) for i, name in enumerate(names)},
        std_uv={name: float(stds[i]) for i, name in enumerate(names)},
        warnings=tuple(warnings),
    )


def scan_runtime_issues(
    samples: np.ndarray,
    timestamps: np.ndarray,
    channel_names: Sequence[str],
    sampling_rate: float,
    thresholds: QualityThresholds,
    montage: dict[str, tuple[float, float]] | None = None,
) -> tuple[QualityIssue, ...]:
    """Scan a live raw EEG window and return all active E2/E3/E5/W1-W6 issues.

    Causal and stateless: unlike `inspect_eeg_quality`, runtime signal degradation
    (e.g., mid-session REF/GND detachment or rate drift) is returned as `QualityIssue`
    items rather than raising `ValueError` and crashing a running experiment.

    Args:
        samples: Raw EEG, shape `(T, C)` (samples, channels), in µV, DC offsets included.
        timestamps: Local LSL sample timestamps, shape `(T,)`, in seconds.
        channel_names: Unique channel names in channel order, length `C`.
        sampling_rate: Nominal sampling rate in Hz; must be positive.
        thresholds: Error and warning thresholds loaded from config (`QualityThresholds`).
        montage: Optional mapping from channel name to `(x, y)` unit-head coordinates.

    Returns:
        Tuple of active `QualityIssue` items found in this buffer slice.
    """
    names = _validate_structure(
        samples, timestamps, channel_names, sampling_rate, montage, thresholds
    )
    _, _, max_gap_s, timing_errors = _check_timing(
        samples, timestamps, sampling_rate, thresholds
    )
    if any(issue.code.startswith("E3_") for issue in timing_errors):
        return tuple(timing_errors)

    dc_means = samples.mean(axis=0)
    centered = samples - dc_means
    stds = centered.std(axis=0)
    issues = [
        *timing_errors,
        *_check_global_amplitude(stds, thresholds),
        *_gather_warnings(
            centered,
            dc_means,
            stds,
            names,
            sampling_rate,
            max_gap_s,
            montage,
            thresholds,
        ),
    ]
    return tuple(issues)


def _validate_structure(
    samples: np.ndarray,
    timestamps: np.ndarray,
    channel_names: Sequence[str],
    sampling_rate: float,
    montage: dict[str, tuple[float, float]] | None,
    thresholds: QualityThresholds,
) -> tuple[str, ...]:
    """Validate array shapes, nominal rate, sample minimum (E1), and channels (E4)."""
    if (
        not isinstance(samples, np.ndarray)
        or samples.ndim != 2
        or samples.shape[1] == 0
    ):
        shape = getattr(samples, "shape", type(samples).__name__)
        raise ValueError(
            f"Expected `samples` to be a 2D numpy array (T, C) with C > 0, received {shape}."
        )
    if not isinstance(timestamps, np.ndarray) or timestamps.shape != (
        samples.shape[0],
    ):
        shape = getattr(timestamps, "shape", type(timestamps).__name__)
        raise ValueError(
            f"Expected `timestamps` of shape ({samples.shape[0]},), received {shape}."
        )
    if sampling_rate <= 0:
        raise ValueError(
            f"Expected positive `sampling_rate` in Hz, received {sampling_rate}."
        )
    if samples.shape[0] < MIN_INSPECT_SAMPLES:
        raise ValueError(
            f"Expected at least {MIN_INSPECT_SAMPLES} samples, received {samples.shape[0]} (E1)."
        )

    names = tuple(channel_names)
    if len(names) != samples.shape[1] or len(set(names)) != len(names):
        raise ValueError(
            f"Expected {samples.shape[1]} unique `channel_names`, received {names} (E4)."
        )
    if missing_req := [ch for ch in thresholds.required_channels if ch not in names]:
        raise ValueError(f"Expected required channels {missing_req} in {names} (E4).")
    if montage is not None and (
        missing_pos := [ch for ch in names if ch not in montage]
    ):
        raise ValueError(
            f"Expected `montage` to contain {missing_pos}, received {sorted(montage)} (E4)."
        )
    return names


def _check_timing(
    samples: np.ndarray,
    timestamps: np.ndarray,
    sampling_rate: float,
    thresholds: QualityThresholds,
) -> tuple[float, float, float, list[QualityIssue]]:
    """Check finite values and monotonic timestamps (E3), plus empirical rate (E2)."""
    if not np.all(np.isfinite(samples)) or not np.all(np.isfinite(timestamps)):
        return (
            0.0,
            0.0,
            0.0,
            [
                QualityIssue(
                    "E3_nonfinite",
                    "stream",
                    "Expected finite `samples` and `timestamps`, received NaN or Inf (E3).",
                )
            ],
        )

    deltas = np.diff(timestamps)
    if np.any(deltas <= 0):
        min_delta = float(deltas.min())
        return (
            0.0,
            0.0,
            min_delta,
            [
                QualityIssue(
                    "E3_monotonic",
                    "stream",
                    f"Expected strictly increasing `timestamps`, received min step {min_delta} s (E3).",
                )
            ],
        )

    span_s = float(timestamps[-1] - timestamps[0])
    effective_rate = (len(timestamps) - 1) / span_s
    errors: list[QualityIssue] = []
    if abs(effective_rate - sampling_rate) / sampling_rate > thresholds.rate_tolerance:
        errors.append(
            QualityIssue(
                "E2_sampling_rate",
                "stream",
                f"Expected effective sampling rate within {thresholds.rate_tolerance:.0%} "
                f"of {sampling_rate} Hz, received {effective_rate:.2f} Hz (E2).",
            )
        )
    return span_s, effective_rate, float(deltas.max()), errors


def _check_global_amplitude(
    stds: np.ndarray, thresholds: QualityThresholds
) -> list[QualityIssue]:
    """Check for dead stream / wrong units or global REF/GND detachment (E5)."""
    issues: list[QualityIssue] = []
    if np.all(stds < thresholds.min_global_std_uv):
        issues.append(
            QualityIssue(
                "E5_dead_or_units",
                "stream",
                f"Expected channel stds >= {thresholds.min_global_std_uv} µV, received max "
                f"std {float(stds.max()):.4g} µV (E5: dead stream or wrong units).",
            )
        )
    saturated_fraction = float(np.mean(stds > thresholds.saturation_std_uv))
    if saturated_fraction >= thresholds.saturated_fraction_limit:
        issues.append(
            QualityIssue(
                "E5_ref_gnd_saturation",
                "stream",
                f"Expected fewer than {thresholds.saturated_fraction_limit:.0%} saturated "
                f"channels (> {thresholds.saturation_std_uv} µV), received "
                f"{saturated_fraction:.0%} (E5: check REF/GND electrodes).",
            )
        )
    return issues


def _gather_warnings(
    centered: np.ndarray,
    dc_means: np.ndarray,
    stds: np.ndarray,
    names: tuple[str, ...],
    sampling_rate: float,
    max_gap_s: float,
    montage: dict[str, tuple[float, float]] | None,
    thresholds: QualityThresholds,
) -> list[QualityIssue]:
    """Collect per-channel (W1-W4), gel-bridge (W5), and timestamp-gap (W6) warnings."""
    warnings = [
        *_collect_channel_warnings(
            centered, dc_means, stds, names, sampling_rate, thresholds
        ),
        *_collect_bridge_warnings(centered, stds, names, montage, thresholds),
    ]
    if max_gap_s > thresholds.max_gap_s:
        warnings.append(
            QualityIssue(
                "W6_timestamp_gap",
                "stream",
                f"Max inter-sample gap {max_gap_s * 1e3:.1f} ms exceeds "
                f"{thresholds.max_gap_s * 1e3:.1f} ms (W6).",
            )
        )
    return warnings


def _collect_channel_warnings(
    centered: np.ndarray,
    dc_means: np.ndarray,
    stds: np.ndarray,
    names: tuple[str, ...],
    sampling_rate: float,
    thresholds: QualityThresholds,
) -> list[QualityIssue]:
    """Check per-channel 50 Hz line noise (W1), DC offset (W2), flat (W3), and noise (W4)."""
    warnings: list[QualityIssue] = []
    line_ratios = _compute_line_noise_ratios(centered, sampling_rate, thresholds)

    for idx, name in enumerate(names):
        if abs(dc_means[idx]) > thresholds.max_dc_offset_uv:
            warnings.append(
                QualityIssue(
                    "W2_dc_offset",
                    name,
                    f"{name} mean={dc_means[idx]:.0f} µV exceeds ±{thresholds.max_dc_offset_uv:.0f} µV (W2).",
                )
            )
        if stds[idx] < thresholds.flat_std_uv:
            warnings.append(
                QualityIssue(
                    "W3_flat",
                    name,
                    f"{name} std={stds[idx]:.3f} µV < {thresholds.flat_std_uv} µV (W3).",
                )
            )
            continue
        if stds[idx] > thresholds.noisy_std_uv:
            warnings.append(
                QualityIssue(
                    "W4_noisy",
                    name,
                    f"{name} std={stds[idx]:.1f} µV > {thresholds.noisy_std_uv} µV (W4).",
                )
            )
        if (
            line_ratios is not None
            and line_ratios[idx] > thresholds.max_line_to_eeg_ratio
        ):
            warnings.append(
                QualityIssue(
                    "W1_line_noise",
                    name,
                    f"{name} line/EEG power ratio={line_ratios[idx]:.2f} > "
                    f"{thresholds.max_line_to_eeg_ratio} (W1).",
                )
            )
    return warnings


def _compute_line_noise_ratios(
    centered: np.ndarray,
    sampling_rate: float,
    thresholds: QualityThresholds,
) -> np.ndarray | None:
    """Return per-channel ratio of line-band power to EEG-band power, or None if unresolvable."""
    if thresholds.line_band_hz[1] >= sampling_rate / 2:
        return None
    frequencies, psd = periodogram(
        centered, sampling_rate, window="hann", scaling="density", axis=0
    )
    eeg_mask = (frequencies >= thresholds.eeg_band_hz[0]) & (
        frequencies < thresholds.eeg_band_hz[1]
    )
    line_mask = (frequencies >= thresholds.line_band_hz[0]) & (
        frequencies <= thresholds.line_band_hz[1]
    )
    if not np.any(eeg_mask) or not np.any(line_mask):
        return None
    eeg_power = psd[eeg_mask].sum(axis=0)
    line_power = psd[line_mask].sum(axis=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(eeg_power > 0, line_power / eeg_power, np.inf)


def _collect_bridge_warnings(
    centered: np.ndarray,
    stds: np.ndarray,
    names: tuple[str, ...],
    montage: dict[str, tuple[float, float]] | None,
    thresholds: QualityThresholds,
) -> list[QualityIssue]:
    """Detect potential conductive-gel bridges between electrodes that touch (W5).

    Touching means next to each other on the 10-10 grid, diagonals included
    (`ten_ten.adjacent_pairs`). Runs only when a montage is given.
    """
    if montage is None:
        return []
    warnings: list[QualityIssue] = []
    index = {name: i for i, name in enumerate(names)}
    for a, b in adjacent_pairs(names):
        i, j = index[a], index[b]
        if stds[i] < thresholds.flat_std_uv or stds[j] < thresholds.flat_std_uv:
            continue
        diff_std = float(np.std(centered[:, i] - centered[:, j]))
        if diff_std < thresholds.bridge_diff_std_uv:
            pair = f"{a}-{b}"
            warnings.append(
                QualityIssue(
                    "W5_gel_bridge",
                    pair,
                    f"{pair} diff std={diff_std:.3f} µV < {thresholds.bridge_diff_std_uv} µV (W5).",
                )
            )
    return warnings
