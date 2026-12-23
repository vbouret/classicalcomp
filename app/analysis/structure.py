from collections import Counter

import librosa
import numpy as np

from app.schemas import AnalysisSeries, KeySegment, SectionComparison


def summarize_key_stability(
    key_timeline: list[KeySegment],
) -> tuple[float, float, float, int, int]:
    """Compute (key_match_pct, mean_conf_a, mean_conf_b, changes_a, changes_b)."""
    if not key_timeline:
        return 0.0, 0.0, 0.0, 0, 0

    matches = sum(1 for seg in key_timeline if seg.key_a == seg.key_b)
    match_pct = round(matches / len(key_timeline) * 100.0, 1)
    mean_conf_a = round(float(np.mean([seg.confidence_a for seg in key_timeline])), 3)
    mean_conf_b = round(float(np.mean([seg.confidence_b for seg in key_timeline])), 3)

    changes_a = sum(
        1
        for i in range(1, len(key_timeline))
        if key_timeline[i].key_a != key_timeline[i - 1].key_a
    )
    changes_b = sum(
        1
        for i in range(1, len(key_timeline))
        if key_timeline[i].key_b != key_timeline[i - 1].key_b
    )
    return match_pct, mean_conf_a, mean_conf_b, changes_a, changes_b


def _dominant_key_in_range(
    key_timeline: list[KeySegment],
    start_sec: float,
    end_sec: float,
    side: str,
) -> str:
    keys: list[str] = []
    for seg in key_timeline:
        mid = 0.5 * (seg.start_sec + seg.end_sec)
        if start_sec <= mid <= end_sec:
            keys.append(seg.key_a if side == "a" else seg.key_b)
    if not keys:
        return "Unknown"
    return Counter(keys).most_common(1)[0][0]


def _ritardando_delta(tempo_slice: np.ndarray) -> float:
    """Estimate cadence broadening difference (B relative to A) near end of a section.

    Negative values indicate B slows down more sharply than A approaching the boundary.
    """
    n = len(tempo_slice)
    if n < 6:
        return 0.0
    tail_len = min(8, max(3, n // 4))
    head = tempo_slice[-2 * tail_len : -tail_len] if n >= 2 * tail_len else tempo_slice[: n - tail_len]
    tail = tempo_slice[-tail_len:]
    if head.size == 0 or tail.size == 0:
        return 0.0
    return round(float(np.mean(tail) - np.mean(head)), 1)


def segment_and_compare_structure(
    chroma_a: np.ndarray,
    time_a: np.ndarray,
    time_b: np.ndarray,
    series: AnalysisSeries,
    key_timeline: list[KeySegment],
    feature_rate: float,
) -> list[SectionComparison]:
    """Detect formal sections via agglomerative clustering on chroma and compare A vs. B."""
    if len(time_a) < 8 or chroma_a.shape[1] < 16:
        return []

    duration_a = float(time_a[-1])
    if duration_a < 25.0:
        k = 2
    else:
        # Roughly 1 section per 65 seconds, clamped to [4, 8]
        k = int(min(8, max(4, round(duration_a / 65.0))))

    # Downsample chroma to ~1 Hz for fast, memory-safe structural segmentation
    step = max(1, int(round(feature_rate)))
    chroma_ds = chroma_a[:, ::step]
    if chroma_ds.shape[1] <= k + 1:
        boundaries_sec = np.linspace(0.0, duration_a, num=min(k, 2) + 1)
    else:
        try:
            bounds = librosa.segment.agglomerative(chroma_ds, k=k)
            bounds = np.unique(np.concatenate(([0], bounds, [chroma_ds.shape[1] - 1])))
            boundaries_sec = np.clip(bounds * (step / float(feature_rate)), 0.0, duration_a)
            boundaries_sec[0] = 0.0
            boundaries_sec[-1] = duration_a
        except Exception:
            boundaries_sec = np.linspace(0.0, duration_a, num=k + 1)

    tempo_arr = np.asarray(series.tempo_ratio_pct, dtype=np.float64)
    loud_arr = np.asarray(series.loudness_delta_db, dtype=np.float64)
    bright_arr = np.asarray(series.brightness_delta_hz, dtype=np.float64)

    sections: list[SectionComparison] = []
    for idx in range(len(boundaries_sec) - 1):
        s_a = float(boundaries_sec[idx])
        e_a = float(boundaries_sec[idx + 1])
        if e_a - s_a < 3.0 and len(boundaries_sec) > 2:
            continue

        mask = (time_a >= s_a) & (time_a <= e_a)
        if not np.any(mask):
            continue

        s_b = float(np.interp(s_a, time_a, time_b))
        e_b = float(np.interp(e_a, time_a, time_b))

        tempo_slice = tempo_arr[mask]
        sections.append(
            SectionComparison(
                index=len(sections) + 1,
                label=f"Section {len(sections) + 1}",
                start_a_sec=round(s_a, 1),
                end_a_sec=round(e_a, 1),
                start_b_sec=round(s_b, 1),
                end_b_sec=round(e_b, 1),
                avg_tempo_ratio_pct=round(float(np.mean(tempo_slice)), 1),
                avg_loudness_delta_db=round(float(np.mean(loud_arr[mask])), 2),
                avg_brightness_delta_hz=round(float(np.mean(bright_arr[mask])), 1),
                ritardando_delta_pct=_ritardando_delta(tempo_slice),
                dominant_key_a=_dominant_key_in_range(key_timeline, s_a, e_a, "a"),
                dominant_key_b=_dominant_key_in_range(key_timeline, s_a, e_a, "b"),
            )
        )

    return sections
