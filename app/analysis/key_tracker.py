from collections import Counter

import numpy as np

from app.config import FEATURE_RATE, KEY_HOP_SEC, KEY_WINDOW_SEC
from app.schemas import KeySegment

PITCH_CLASSES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]

# Krumhansl-Kessler (1982) key profiles
MAJOR_PROFILE = np.array(
    [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88],
    dtype=np.float64,
)
MINOR_PROFILE = np.array(
    [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17],
    dtype=np.float64,
)

# Precompute centered & normalized profiles for fast Pearson correlation
_KEY_NAMES: list[str] = []
_PROFILES: list[np.ndarray] = []

for i, pc in enumerate(PITCH_CLASSES):
    maj = np.roll(MAJOR_PROFILE, i)
    maj_c = maj - np.mean(maj)
    _PROFILES.append(maj_c / (np.linalg.norm(maj_c) + 1e-12))
    _KEY_NAMES.append(f"{pc} major")

    min_p = np.roll(MINOR_PROFILE, i)
    min_c = min_p - np.mean(min_p)
    _PROFILES.append(min_c / (np.linalg.norm(min_c) + 1e-12))
    _KEY_NAMES.append(f"{pc} minor")

_PROFILE_MATRIX = np.vstack(_PROFILES)  # (24, 12)


def estimate_key(chroma_vector: np.ndarray) -> tuple[str, float]:
    """Estimate key name and Pearson correlation confidence from a 12-bin chroma vector."""
    v = np.asarray(chroma_vector, dtype=np.float64)
    if v.shape != (12,) or np.allclose(v, 0.0):
        return "Unknown", 0.0
    v_c = v - np.mean(v)
    norm = np.linalg.norm(v_c)
    if norm < 1e-12:
        return "Unknown", 0.0
    scores = _PROFILE_MATRIX @ (v_c / norm)
    best_idx = int(np.argmax(scores))
    return _KEY_NAMES[best_idx], round(float(scores[best_idx]), 3)


def _smooth_keys(keys: list[str]) -> list[str]:
    """Apply a 3-window majority vote to reduce flickering during modulations."""
    n = len(keys)
    if n < 3:
        return list(keys)
    smoothed = list(keys)
    for i in range(1, n - 1):
        window = [keys[i - 1], keys[i], keys[i + 1]]
        most_common, count = Counter(window).most_common(1)[0]
        if count >= 2:
            smoothed[i] = most_common
    return smoothed


def track_keys(
    chroma_a: np.ndarray,
    chroma_b: np.ndarray,
    time_a_grid: np.ndarray,
    time_b_grid: np.ndarray,
    feature_rate: float = FEATURE_RATE,
    window_sec: float = KEY_WINDOW_SEC,
    hop_sec: float = KEY_HOP_SEC,
) -> list[KeySegment]:
    """Compute a sliding-window Krumhansl-Schmuckler key timeline for both recordings."""
    if chroma_a.shape[1] == 0 or chroma_b.shape[1] == 0 or len(time_a_grid) == 0:
        return []

    duration_a = float(time_a_grid[-1])
    if duration_a <= 0:
        return []

    eff_window = min(window_sec, max(duration_a, 1.0))
    eff_hop = min(hop_sec, max(eff_window / 2.0, 1.0))

    raw_segments: list[tuple[float, float, str, float, str, float]] = []

    if duration_a <= eff_window:
        centers = [duration_a / 2.0]
    else:
        starts = np.arange(0.0, duration_a - eff_window + 1e-6, eff_hop)
        centers = [float(s + eff_window / 2.0) for s in starts]
        if centers[-1] < duration_a - eff_window / 2.0 - 0.5:
            centers.append(max(duration_a - eff_window / 2.0, eff_window / 2.0))

    n_frames_a = chroma_a.shape[1]
    n_frames_b = chroma_b.shape[1]

    for c_a in centers:
        start_a = max(0.0, c_a - eff_window / 2.0)
        end_a = min(duration_a, c_a + eff_window / 2.0)

        fa0 = max(0, min(n_frames_a - 1, int(round(start_a * feature_rate))))
        fa1 = max(fa0 + 1, min(n_frames_a, int(round(end_a * feature_rate))))

        start_b = float(np.interp(start_a, time_a_grid, time_b_grid))
        end_b = float(np.interp(end_a, time_a_grid, time_b_grid))
        fb0 = max(0, min(n_frames_b - 1, int(round(start_b * feature_rate))))
        fb1 = max(fb0 + 1, min(n_frames_b, int(round(end_b * feature_rate))))

        key_a, conf_a = estimate_key(np.mean(chroma_a[:, fa0:fa1], axis=1))
        key_b, conf_b = estimate_key(np.mean(chroma_b[:, fb0:fb1], axis=1))
        raw_segments.append((round(start_a, 2), round(end_a, 2), key_a, conf_a, key_b, conf_b))

    smoothed_a = _smooth_keys([s[2] for s in raw_segments])
    smoothed_b = _smooth_keys([s[4] for s in raw_segments])

    return [
        KeySegment(
            start_sec=seg[0],
            end_sec=seg[1],
            key_a=ka,
            confidence_a=seg[3],
            key_b=kb,
            confidence_b=seg[5],
        )
        for seg, ka, kb in zip(raw_segments, smoothed_a, smoothed_b)
    ]
