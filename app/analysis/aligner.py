import librosa
import numpy as np
from synctoolbox.dtw.mrmsdtw import sync_via_mrmsdtw

from app.config import FEATURE_RATE, HOP_LENGTH, MRMSDTW_STEP_WEIGHTS, SR


def extract_chroma_cqt(
    y: np.ndarray,
    sr: int = SR,
    hop_length: int = HOP_LENGTH,
    chunk_sec: float = 120.0,
) -> np.ndarray:
    """Extract L2-normalized CQT chromagram of shape (12, T) in memory-safe chunks."""
    if y.size == 0:
        return np.zeros((12, 0), dtype=np.float32)

    frames_per_chunk = max(1, int(round((chunk_sec * sr) / hop_length)))
    samples_per_chunk = frames_per_chunk * hop_length

    # Short tracks run in a single pass
    if y.size <= samples_per_chunk:
        chroma = librosa.feature.chroma_cqt(
            y=y,
            sr=sr,
            hop_length=hop_length,
            norm=2,
        )
        return np.nan_to_num(chroma, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32, copy=False)

    # Overlap by 2 seconds on each side to avoid boundary artifacts in CQT low octaves
    pad_frames = max(1, int(round((2.0 * sr) / hop_length)))
    pad_samples = pad_frames * hop_length
    chunks: list[np.ndarray] = []

    for start_sample in range(0, y.size, samples_per_chunk):
        end_sample = min(y.size, start_sample + samples_per_chunk)
        left_pad = min(pad_samples, start_sample)
        right_pad = min(pad_samples, y.size - end_sample)

        seg = y[start_sample - left_pad : end_sample + right_pad]
        c_seg = librosa.feature.chroma_cqt(
            y=seg,
            sr=sr,
            hop_length=hop_length,
            norm=2,
        )
        drop_left = left_pad // hop_length
        keep_frames = (end_sample - start_sample + hop_length - 1) // hop_length
        c_keep = c_seg[:, drop_left : drop_left + keep_frames]
        chunks.append(np.nan_to_num(c_keep, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32, copy=False))

    return np.concatenate(chunks, axis=1)


def align_recordings(
    chroma_a: np.ndarray,
    chroma_b: np.ndarray,
    feature_rate: float = FEATURE_RATE,
    step_weights: list[float] | None = None,
) -> np.ndarray:
    """Synchronize two chromagrams using synctoolbox MrMsDTW.

    Returns warping path array `wp` of shape (2, N) where row 0 indexes
    frames of Recording A and row 1 indexes frames of Recording B.
    """
    if chroma_a.shape[1] == 0 or chroma_b.shape[1] == 0:
        raise ValueError("Cannot align empty chroma features.")

    weights = np.array(step_weights or MRMSDTW_STEP_WEIGHTS, dtype=np.float64)

    # synctoolbox expects shape (12, T) and feature_rate in Hz.
    # For very short signals (< ~2s), fall back to a small step/subseq window cleanly
    wp = sync_via_mrmsdtw(
        f_chroma1=chroma_a,
        f_chroma2=chroma_b,
        input_feature_rate=feature_rate,
        step_weights=weights,
        verbose=False,
    )
    wp = np.asarray(wp, dtype=np.int64)
    if wp.ndim != 2 or wp.shape[0] != 2 or wp.shape[1] < 2:
        raise RuntimeError(f"Unexpected warping path shape from MrMsDTW: {wp.shape}")

    # Ensure path is ordered monotonically from start to end along A
    if wp[0, 0] > wp[0, -1]:
        wp = wp[:, ::-1]
    return wp


def build_time_mapping(
    wp: np.ndarray,
    hop_length: int,
    sr: int,
    duration_a: float,
    grid_sec: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Project warping path onto a uniform time grid (in seconds) of Recording A.

    Returns (time_a_grid, time_b_grid) of equal length.
    """
    frame_to_sec = hop_length / float(sr)
    a_frames = wp[0]
    b_frames = wp[1]

    unique_a, inv_idx = np.unique(a_frames, return_inverse=True)
    # Use median B frame for each unique A frame to resist vertical plateaus
    b_sum = np.bincount(inv_idx, weights=b_frames.astype(np.float64))
    b_cnt = np.bincount(inv_idx)
    b_avg = b_sum / np.maximum(b_cnt, 1)

    t_a_wp = unique_a * frame_to_sec
    t_b_wp = b_avg * frame_to_sec

    if duration_a <= 0:
        return np.array([0.0]), np.array([0.0])

    # Build uniform 1-second (or grid_sec) grid covering [0, duration_a]
    if duration_a < grid_sec:
        time_a_grid = np.array([0.0, round(duration_a, 3)], dtype=np.float64)
    else:
        time_a_grid = np.arange(0.0, duration_a + 1e-9, grid_sec, dtype=np.float64)
        if time_a_grid[-1] < duration_a - 0.25:
            time_a_grid = np.append(time_a_grid, duration_a)

    time_b_grid = np.interp(time_a_grid, t_a_wp, t_b_wp)
    # Enforce non-decreasing monotonicity
    time_b_grid = np.maximum.accumulate(time_b_grid)
    return time_a_grid, time_b_grid
