"""Clock-model estimation from shared synchronization anchors.

Model: delta(t) = offset + drift * (t - origin), where t is the *source's own* time and
delta is source minus reference. Expressing delta in source time makes correction direct:
corrected = t - delta(t), with no inversion.
"""

from __future__ import annotations

from typing import Literal

import numpy as np
from pydantic import BaseModel

MIN_ANCHORS_FOR_DRIFT = 6
MAX_ANCHORS_FOR_SLOPE = 400  # Theil-Sen is quadratic in the number of anchors
RESIDUAL_FLOOR_S = 0.02  # do not reject anchors for disagreeing by less than this


class ClockEstimate(BaseModel):
    source_id: str
    status: Literal["reference", "ok", "insufficient_anchors", "inconsistent_anchors", "disabled"]
    model: Literal["none", "offset", "linear"] = "none"
    offset_s: float = 0.0
    drift_ppm: float = 0.0
    origin: float = 0.0
    anchors_used: int = 0
    anchors_rejected: int = 0
    residual_sigma_s: float | None = None
    standard_error_s: float | None = None

    def correct(self, t: np.ndarray) -> np.ndarray:
        if self.status != "ok":
            return t
        return t - (self.offset_s + self.drift_ppm * 1e-6 * (t - self.origin))


def _outlier_limit(residuals: np.ndarray) -> float:
    """Residual size beyond which an anchor is rejected, from the median absolute deviation.

    The 1 + 5/n factor widens the limit for small samples, where the MAD is often far too small
    by chance and would throw away good anchors.
    """
    n = len(residuals)
    mad = float(np.median(np.abs(residuals - np.median(residuals))))
    return max(3.5 * 1.4826 * mad * (1 + 5 / n), RESIDUAL_FLOOR_S)


def _sigma(residuals: np.ndarray, parameters: int) -> float | None:
    """Residual standard deviation, corrected for fitted parameters.

    Used after outliers are gone. The MAD is not reused here: with a handful of anchors it can
    collapse to almost zero, which makes a noisy slope look highly significant.
    """
    dof = len(residuals) - parameters
    return float(np.sqrt(np.sum(residuals**2) / dof)) if dof > 0 else None


def _theil_sen(t: np.ndarray, d: np.ndarray) -> float:
    """Median of pairwise slopes: tolerates a minority of bad anchors, unlike least squares."""
    if len(t) > MAX_ANCHORS_FOR_SLOPE:
        pick = np.linspace(0, len(t) - 1, MAX_ANCHORS_FOR_SLOPE).astype(int)
        t, d = t[pick], d[pick]
    i, j = np.triu_indices(len(t), k=1)
    dt = t[j] - t[i]
    ok = dt != 0
    return float(np.median((d[j] - d[i])[ok] / dt[ok])) if ok.any() else 0.0


def estimate_clock(
    source_id: str,
    source_anchors: dict[str, float],
    reference_anchors: dict[str, float],
    *,
    min_anchors: int = 2,
    model: Literal["auto", "offset", "linear"] = "auto",
    max_standard_error_s: float = 1.5,
) -> ClockEstimate:
    """Estimate one source's clock against the reference.

    Declines (rather than guesses) when too few anchors are shared, or when they disagree so
    much that the estimate is less precise than the matching window it is meant to serve.
    """
    shared = sorted(source_anchors.keys() & reference_anchors.keys())
    n = len(shared)
    if n < min_anchors:
        return ClockEstimate(source_id=source_id, status="insufficient_anchors", anchors_used=n)

    t = np.array([source_anchors[k] for k in shared])
    order = np.argsort(t, kind="stable")
    t = t[order]
    d = t - np.array([reference_anchors[k] for k in shared])[order]
    origin = float(np.median(t))

    def fit(t_: np.ndarray, d_: np.ndarray, linear: bool) -> tuple[float, float]:
        slope = _theil_sen(t_, d_) if linear else 0.0
        return float(np.median(d_ - slope * (t_ - origin))), slope

    def reject_outliers(linear: bool) -> np.ndarray:
        offset, slope = fit(t, d, linear)
        residuals = d - offset - slope * (t - origin)
        return np.abs(residuals) <= _outlier_limit(residuals)

    linear = False
    if model != "offset" and n >= MIN_ANCHORS_FOR_DRIFT:
        keep = reject_outliers(linear=True)
        if keep.sum() >= MIN_ANCHORS_FOR_DRIFT:
            offset, slope = fit(t[keep], d[keep], True)
            sigma = _sigma(d[keep] - offset - slope * (t[keep] - origin), 2)
            span = float(np.ptp(t[keep]))
            # For evenly spaced anchors, slope * span has standard error ~ sigma*sqrt(12/n).
            # Below four of those, a fitted slope may be noise and would hurt extrapolation.
            threshold = 4 * max(sigma, RESIDUAL_FLOOR_S) * np.sqrt(12 / keep.sum())
            linear = model == "linear" or abs(slope) * span > threshold
    if not linear:
        keep = reject_outliers(linear=False)

    offset, slope = fit(t[keep], d[keep], linear)
    used = int(keep.sum())
    sigma = _sigma(d[keep] - offset - slope * (t[keep] - origin), 2 if linear else 1)
    # One anchor gives an offset but no way to check it, so its error is unknown, not zero.
    standard_error = None if sigma is None else float(sigma / np.sqrt(used))
    trustworthy = used >= min_anchors and used > n / 2 and (
        standard_error is None or standard_error <= max_standard_error_s
    )
    return ClockEstimate(
        source_id=source_id,
        status="ok" if trustworthy else "inconsistent_anchors",
        model="linear" if linear else "offset",
        offset_s=offset,
        drift_ppm=slope * 1e6,
        origin=origin,
        anchors_used=used,
        anchors_rejected=n - used,
        residual_sigma_s=sigma,
        standard_error_s=standard_error,
    )
