import librosa
import numpy as np
from scipy.signal import savgol_filter

from app.analysis.aligner import build_time_mapping
from app.config import (
    ANALYSIS_GRID_SEC,
    HOP_LENGTH,
    REPEAT_HIGH_THRESHOLD,
    REPEAT_LOW_THRESHOLD,
    SR,
)
from app.schemas import (
    AnalysisSeries,
    BandBalanceEntry,
    DivergenceHighlight,
    LoudnessHistogram,
    RepeatFlag,
    SummaryStats,
)


def _safe_savgol(values: np.ndarray, window: int = 7, polyorder: int = 2) -> np.ndarray:
    n = len(values)
    if n < 5:
        return values.copy()
    w = min(window, n if n % 2 == 1 else n - 1)
    if w < polyorder + 2:
        return values.copy()
    return savgol_filter(values, window_length=w, polyorder=polyorder)


def _rolling_std(values: np.ndarray, window: int = 15) -> np.ndarray:
    n = len(values)
    if n < 3:
        return np.zeros_like(values)
    half = max(1, window // 2)
    out = np.empty(n, dtype=np.float64)
    for i in range(n):
        lo = max(0, i - half)
        hi = min(n, i + half + 1)
        out[i] = float(np.std(values[lo:hi]))
    return out


def _detect_repeat_flags(
    time_a: np.ndarray,
    time_b: np.ndarray,
    dt_b_per_a: np.ndarray,
    low_thresh: float = REPEAT_LOW_THRESHOLD,
    high_thresh: float = REPEAT_HIGH_THRESHOLD,
) -> list[RepeatFlag]:
    """Identify sustained segments where warping slope collapses (plateau) or spikes (jump)."""
    if len(time_a) < 3:
        return []

    flags: list[RepeatFlag] = []
    current_kind: str | None = None
    start_idx = 0

    def flush(end_idx: int) -> None:
        nonlocal current_kind, start_idx
        if current_kind is None:
            return
        if end_idx - start_idx >= 1:
            avg_ratio = float(np.mean(dt_b_per_a[start_idx : end_idx + 1]))
            flags.append(
                RepeatFlag(
                    start_a_sec=round(float(time_a[start_idx]), 2),
                    end_a_sec=round(float(time_a[end_idx]), 2),
                    start_b_sec=round(float(time_b[start_idx]), 2),
                    end_b_sec=round(float(time_b[end_idx]), 2),
                    kind=current_kind,  # type: ignore[arg-type]
                    avg_dt_ratio=round(avg_ratio, 3),
                )
            )
        current_kind = None

    for i, slope in enumerate(dt_b_per_a):
        kind: str | None = None
        if slope < low_thresh:
            kind = "plateau"
        elif slope > high_thresh:
            kind = "jump"

        if kind == current_kind:
            continue
        flush(i - 1)
        if kind is not None:
            current_kind = kind
            start_idx = i

    flush(len(dt_b_per_a) - 1)
    return flags


def _rms_db_normalized(y: np.ndarray, hop_length: int) -> tuple[np.ndarray, float, float, float]:
    """Compute normalized RMS dB curve, dynamic range (p95-p5), crest factor (dB), and silence %."""
    rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=hop_length)[0]
    eps = 1e-8
    db = 20.0 * np.log10(np.maximum(rms, eps))
    active = db[db > -60.0]
    ref = float(np.median(active)) if active.size > 0 else float(np.median(db))
    norm_db = db - ref

    if active.size >= 4:
        norm_active = active - ref
        dynamic_range = float(np.percentile(norm_active, 95) - np.percentile(norm_active, 5))
    else:
        dynamic_range = 0.0

    # Crest factor: peak sample amplitude vs RMS amplitude (in dB)
    peak = float(np.max(np.abs(y))) if y.size > 0 else 0.0
    overall_rms = float(np.sqrt(np.mean(np.square(y)))) if y.size > 0 else 0.0
    crest_db = 20.0 * np.log10(max(peak, eps) / max(overall_rms, eps)) if overall_rms > eps else 0.0

    # Silence / breath ratio: frames below -35 dB relative to active median
    silence_pct = float(np.mean(norm_db < -35.0) * 100.0) if norm_db.size > 0 else 0.0
    return norm_db, round(dynamic_range, 2), round(crest_db, 2), round(silence_pct, 1)


def _compute_loudness_histogram(loud_a: np.ndarray, loud_b: np.ndarray) -> LoudnessHistogram:
    """Build a comparable normalized loudness distribution histogram (10 bins)."""
    edges = np.linspace(-35.0, 15.0, 11)
    hist_a, _ = np.histogram(np.clip(loud_a, edges[0], edges[-1]), bins=edges)
    hist_b, _ = np.histogram(np.clip(loud_b, edges[0], edges[-1]), bins=edges)
    total_a = max(float(np.sum(hist_a)), 1.0)
    total_b = max(float(np.sum(hist_b)), 1.0)
    labels = [f"{int(edges[i])} to {int(edges[i + 1])} dB" for i in range(len(edges) - 1)]
    return LoudnessHistogram(
        bin_labels=labels,
        pct_a=[round(float(x / total_a * 100.0), 1) for x in hist_a],
        pct_b=[round(float(x / total_b * 100.0), 1) for x in hist_b],
    )


def _compute_band_balance_and_hpss(
    y: np.ndarray,
    sr: int,
    hop_length: int,
    chunk_sec: float = 120.0,
) -> tuple[dict[str, float], np.ndarray, float]:
    """Compute 4-band frequency energy share (%) and HPSS percussive % curve in memory-safe chunks."""
    n_fft = 2048
    freqs = librosa.fft_frequencies(sr=sr, n_fft=n_fft)
    band_masks = {
        "sub_bass": freqs < 250.0,
        "midrange": (freqs >= 250.0) & (freqs < 2000.0),
        "presence": (freqs >= 2000.0) & (freqs < 6000.0),
        "brilliance": freqs >= 6000.0,
    }
    band_sums = {name: 0.0 for name in band_masks}
    total_power = 0.0

    frames_per_chunk = max(1, int(round((chunk_sec * sr) / hop_length)))
    samples_per_chunk = frames_per_chunk * hop_length
    frame_stride = max(1, int(round((sr / hop_length) / 4.0)))
    perc_chunks: list[np.ndarray] = []

    for start_sample in range(0, max(1, y.size), samples_per_chunk):
        end_sample = min(y.size, start_sample + samples_per_chunk)
        seg = y[start_sample:end_sample]
        if seg.size < 64:
            continue
        mag = np.abs(librosa.stft(y=seg, n_fft=n_fft, hop_length=hop_length)).astype(np.float32, copy=False)
        power = np.square(mag)
        total_power += float(np.sum(power))
        for name, mask in band_masks.items():
            band_sums[name] += float(np.sum(power[mask, :]))

        # Downsample frames to ~4 Hz before HPSS median filtering for speed & tiny memory footprint
        mag_ds = mag[:, ::frame_stride]
        if mag_ds.shape[1] >= 10:
            harm, perc = librosa.decompose.hpss(mag_ds, kernel_size=11)
            e_h = np.sum(np.square(harm), axis=0)
            e_p = np.sum(np.square(perc), axis=0)
            perc_ratio_ds = (e_p / np.maximum(e_h + e_p, 1e-12)) * 100.0
            x_old = np.linspace(0.0, 1.0, len(perc_ratio_ds))
            x_new = np.linspace(0.0, 1.0, mag.shape[1])
            perc_chunks.append(np.interp(x_new, x_old, perc_ratio_ds).astype(np.float32))
        else:
            perc_chunks.append(np.zeros(mag.shape[1], dtype=np.float32))

    denom = total_power + 1e-12
    band_pct = {
        name: round(band_sums[name] / denom * 100.0, 1)
        for name in band_masks
    }
    perc_curve = np.concatenate(perc_chunks) if perc_chunks else np.zeros(1, dtype=np.float32)
    mean_perc_pct = round(float(np.mean(perc_curve)), 1) if perc_curve.size > 0 else 0.0
    return band_pct, perc_curve, mean_perc_pct


def _estimate_tuning_cents(y: np.ndarray, sr: int) -> float | None:
    """Estimate tuning offset in cents relative to A=440 Hz."""
    try:
        sample = y[: min(len(y), sr * 90)]
        if sample.size < sr // 2:
            return None
        semitones = float(librosa.estimate_tuning(y=sample, sr=sr))
        return round(semitones * 100.0, 1)
    except Exception:
        return None


def _fmt_time(sec: float) -> str:
    total = int(round(sec))
    mins, rem = divmod(total, 60)
    return f"{mins}:{rem:02d}"


def _pick_top_peaks(
    values: np.ndarray,
    idxs: np.ndarray,
    time_a: np.ndarray,
    *,
    largest: bool,
    max_count: int = 3,
    min_separation_sec: float = 20.0,
) -> list[int]:
    """Greedily pick up to `max_count` distinct peak indices separated by `min_separation_sec`."""
    if idxs.size == 0:
        return []
    order = np.argsort(values[idxs])
    if largest:
        order = order[::-1]
    selected: list[int] = []
    for pos in order:
        idx = int(idxs[pos])
        t = float(time_a[idx])
        if all(abs(t - float(time_a[prev])) >= min_separation_sec for prev in selected):
            selected.append(idx)
            if len(selected) >= max_count:
                break
    return selected


def _compute_highlights(
    time_a: np.ndarray,
    time_b: np.ndarray,
    tempo_ratio_pct: np.ndarray,
    loudness_delta_db: np.ndarray,
    brightness_delta_hz: np.ndarray,
    valid_mask: np.ndarray,
    label_a: str,
    label_b: str,
    max_per_kind: int = 3,
) -> list[DivergenceHighlight]:
    """Select standout, non-overlapping divergence moments for quick A/B listening."""
    if len(time_a) == 0:
        return []

    idxs = np.where(valid_mask)[0]
    if idxs.size == 0:
        idxs = np.arange(len(time_a))

    duration_a = float(time_a[-1]) if len(time_a) > 0 else 0.0
    min_sep = min(20.0, max(5.0, duration_a * 0.08))

    highlights: list[DivergenceHighlight] = []

    for i in _pick_top_peaks(tempo_ratio_pct, idxs, time_a, largest=True, max_count=max_per_kind, min_separation_sec=min_sep):
        val = float(tempo_ratio_pct[i])
        if val > 102.0:
            highlights.append(
                DivergenceHighlight(
                    kind="tempo_faster",
                    time_a_sec=round(float(time_a[i]), 2),
                    time_b_sec=round(float(time_b[i]), 2),
                    value=round(val, 1),
                    unit="%",
                    description=(
                        f"{label_b} is {val - 100.0:.1f}% faster than {label_a} "
                        f"at {_fmt_time(float(time_a[i]))}."
                    ),
                )
            )

    for i in _pick_top_peaks(tempo_ratio_pct, idxs, time_a, largest=False, max_count=max_per_kind, min_separation_sec=min_sep):
        val = float(tempo_ratio_pct[i])
        if val < 98.0:
            highlights.append(
                DivergenceHighlight(
                    kind="tempo_slower",
                    time_a_sec=round(float(time_a[i]), 2),
                    time_b_sec=round(float(time_b[i]), 2),
                    value=round(val, 1),
                    unit="%",
                    description=(
                        f"{label_b} is {100.0 - val:.1f}% slower than {label_a} "
                        f"at {_fmt_time(float(time_a[i]))}."
                    ),
                )
            )

    for i in _pick_top_peaks(loudness_delta_db, idxs, time_a, largest=True, max_count=max_per_kind, min_separation_sec=min_sep):
        val = float(loudness_delta_db[i])
        if val > 1.0:
            highlights.append(
                DivergenceHighlight(
                    kind="louder",
                    time_a_sec=round(float(time_a[i]), 2),
                    time_b_sec=round(float(time_b[i]), 2),
                    value=round(val, 1),
                    unit="dB",
                    description=(
                        f"{label_b} is +{val:.1f} dB louder (normalized) than {label_a} "
                        f"at {_fmt_time(float(time_a[i]))}."
                    ),
                )
            )

    for i in _pick_top_peaks(loudness_delta_db, idxs, time_a, largest=False, max_count=max_per_kind, min_separation_sec=min_sep):
        val = float(loudness_delta_db[i])
        if val < -1.0:
            highlights.append(
                DivergenceHighlight(
                    kind="quieter",
                    time_a_sec=round(float(time_a[i]), 2),
                    time_b_sec=round(float(time_b[i]), 2),
                    value=round(val, 1),
                    unit="dB",
                    description=(
                        f"{label_b} is {val:.1f} dB quieter (normalized) than {label_a} "
                        f"at {_fmt_time(float(time_a[i]))}."
                    ),
                )
            )

    for i in _pick_top_peaks(np.abs(brightness_delta_hz), idxs, time_a, largest=True, max_count=max_per_kind, min_separation_sec=min_sep):
        val = float(brightness_delta_hz[i])
        if abs(val) > 50.0:
            direction = "brighter" if val > 0 else "darker"
            highlights.append(
                DivergenceHighlight(
                    kind="brightness",
                    time_a_sec=round(float(time_a[i]), 2),
                    time_b_sec=round(float(time_b[i]), 2),
                    value=round(val, 0),
                    unit="Hz",
                    description=(
                        f"{label_b} sounds {direction} ({val:+.0f} Hz centroid delta) "
                        f"than {label_a} at {_fmt_time(float(time_a[i]))}."
                    ),
                )
            )

    return highlights


def _extract_track_features_chunked(
    y: np.ndarray,
    sr: int,
    hop_length: int,
    chunk_sec: float = 120.0,
) -> tuple[np.ndarray, float, float, float, np.ndarray, np.ndarray, dict[str, float], np.ndarray, float]:
    """Extract RMS dB, dynamic range, crest factor, silence %, centroid, onset strength,
    4-band balance, and HPSS percussive % curve in a single memory-safe chunked pass.
    """
    n_fft = 2048
    eps = 1e-8
    freqs = librosa.fft_frequencies(sr=sr, n_fft=n_fft)
    band_masks = {
        "sub_bass": freqs < 250.0,
        "midrange": (freqs >= 250.0) & (freqs < 2000.0),
        "presence": (freqs >= 2000.0) & (freqs < 6000.0),
        "brilliance": freqs >= 6000.0,
    }
    band_sums = {name: 0.0 for name in band_masks}
    total_power = 0.0

    # Crest factor: peak sample amplitude vs overall RMS amplitude (in dB)
    peak = float(np.max(np.abs(y))) if y.size > 0 else 0.0
    overall_rms = float(np.sqrt(np.mean(np.square(y)))) if y.size > 0 else 0.0
    crest_db = 20.0 * np.log10(max(peak, eps) / max(overall_rms, eps)) if overall_rms > eps else 0.0

    frames_per_chunk = max(1, int(round((chunk_sec * sr) / hop_length)))
    samples_per_chunk = frames_per_chunk * hop_length
    frame_stride = max(1, int(round((sr / hop_length) / 4.0)))

    rms_chunks: list[np.ndarray] = []
    cent_chunks: list[np.ndarray] = []
    onset_chunks: list[np.ndarray] = []
    perc_chunks: list[np.ndarray] = []

    for start_sample in range(0, max(1, y.size), samples_per_chunk):
        end_sample = min(y.size, start_sample + samples_per_chunk)
        seg = y[start_sample:end_sample]
        if seg.size < 64:
            continue

        mag = np.abs(librosa.stft(y=seg, n_fft=n_fft, hop_length=hop_length)).astype(np.float32, copy=False)
        power = np.square(mag)

        # RMS from spectrogram chunk (avoids extra full-track framing)
        rms_seg = librosa.feature.rms(S=mag, frame_length=n_fft)[0]
        rms_chunks.append(rms_seg.astype(np.float32, copy=False))

        # Spectral centroid from spectrogram chunk
        cent_seg = librosa.feature.spectral_centroid(S=mag, sr=sr, freq=freqs)[0]
        cent_chunks.append(cent_seg.astype(np.float32, copy=False))

        # Onset strength from log-magnitude mel-free spectral flux (tiny & accurate)
        log_mag = np.log1p(mag)
        if log_mag.shape[1] >= 2:
            flux = np.mean(np.maximum(0.0, np.diff(log_mag, axis=1)), axis=0)
            flux = np.concatenate(([0.0], flux))
        else:
            flux = np.zeros(log_mag.shape[1], dtype=np.float32)
        onset_chunks.append(flux.astype(np.float32, copy=False))

        # 4-band power sums
        total_power += float(np.sum(power))
        for name, mask in band_masks.items():
            band_sums[name] += float(np.sum(power[mask, :]))

        # Downsampled HPSS (~4 Hz)
        mag_ds = mag[:, ::frame_stride]
        if mag_ds.shape[1] >= 10:
            harm, perc = librosa.decompose.hpss(mag_ds, kernel_size=11)
            e_h = np.sum(np.square(harm), axis=0)
            e_p = np.sum(np.square(perc), axis=0)
            perc_ratio_ds = (e_p / np.maximum(e_h + e_p, 1e-12)) * 100.0
            x_old = np.linspace(0.0, 1.0, len(perc_ratio_ds))
            x_new = np.linspace(0.0, 1.0, mag.shape[1])
            perc_chunks.append(np.interp(x_new, x_old, perc_ratio_ds).astype(np.float32))
        else:
            perc_chunks.append(np.zeros(mag.shape[1], dtype=np.float32))

    rms_all = np.concatenate(rms_chunks) if rms_chunks else np.zeros(1, dtype=np.float32)
    db = 20.0 * np.log10(np.maximum(rms_all, eps))
    active = db[db > -60.0]
    ref = float(np.median(active)) if active.size > 0 else float(np.median(db))
    norm_db = db - ref
    if active.size >= 4:
        norm_active = active - ref
        dynamic_range = float(np.percentile(norm_active, 95) - np.percentile(norm_active, 5))
    else:
        dynamic_range = 0.0
    silence_pct = float(np.mean(norm_db < -35.0) * 100.0) if norm_db.size > 0 else 0.0

    cent_all = np.concatenate(cent_chunks) if cent_chunks else np.zeros(1, dtype=np.float32)
    onset_all = np.concatenate(onset_chunks) if onset_chunks else np.zeros(1, dtype=np.float32)
    perc_curve = np.concatenate(perc_chunks) if perc_chunks else np.zeros(1, dtype=np.float32)

    denom = total_power + 1e-12
    band_pct = {name: round(band_sums[name] / denom * 100.0, 1) for name in band_masks}
    mean_perc_pct = round(float(np.mean(perc_curve)), 1) if perc_curve.size > 0 else 0.0

    return (
        norm_db,
        round(dynamic_range, 2),
        round(crest_db, 2),
        round(silence_pct, 1),
        cent_all,
        onset_all,
        band_pct,
        perc_curve,
        mean_perc_pct,
    )


def compute_aligned_features(
    y_a: np.ndarray,
    y_b: np.ndarray,
    wp: np.ndarray,
    label_a: str,
    label_b: str,
    sr: int = SR,
    hop_length: int = HOP_LENGTH,
    grid_sec: float = ANALYSIS_GRID_SEC,
) -> tuple[
    np.ndarray,
    np.ndarray,
    AnalysisSeries,
    SummaryStats,
    list[DivergenceHighlight],
    list[RepeatFlag],
    list[BandBalanceEntry],
    LoudnessHistogram,
]:
    """Compute aligned tempo, rubato, loudness, brightness, articulation, HPSS, bands & summary."""
    duration_a = len(y_a) / float(sr)
    duration_b = len(y_b) / float(sr)

    time_a, time_b = build_time_mapping(wp, hop_length=hop_length, sr=sr, duration_a=duration_a, grid_sec=grid_sec)
    time_drift = time_b - time_a

    # Instantaneous warping derivative dt_b / dt_a
    if len(time_a) >= 2:
        dt_b_per_a = np.gradient(time_b, time_a)
    else:
        dt_b_per_a = np.ones_like(time_a)

    repeat_flags = _detect_repeat_flags(time_a, time_b, dt_b_per_a)
    valid_mask = (dt_b_per_a >= REPEAT_LOW_THRESHOLD) & (dt_b_per_a <= REPEAT_HIGH_THRESHOLD)

    safe_slope = np.clip(dt_b_per_a, 0.25, 4.0)
    raw_tempo_ratio = (1.0 / safe_slope) * 100.0
    tempo_ratio_pct = _safe_savgol(raw_tempo_ratio, window=9, polyorder=2)
    tempo_ratio_pct = np.clip(tempo_ratio_pct, 25.0, 400.0)
    rubato_volatility = _rolling_std(tempo_ratio_pct, window=15)

    # Single-pass chunked extraction per track (memory-safe even for 30–60 min symphonies)
    (
        rms_db_a,
        dr_a,
        crest_a,
        silence_a,
        cent_a_raw,
        onset_a,
        bands_a,
        perc_curve_a,
        perc_pct_a,
    ) = _extract_track_features_chunked(y_a, sr=sr, hop_length=hop_length)
    (
        rms_db_b,
        dr_b,
        crest_b,
        silence_b,
        cent_b_raw,
        onset_b,
        bands_b,
        perc_curve_b,
        perc_pct_b,
    ) = _extract_track_features_chunked(y_b, sr=sr, hop_length=hop_length)

    t_frames_a = np.arange(len(rms_db_a)) * (hop_length / float(sr))
    t_frames_b = np.arange(len(rms_db_b)) * (hop_length / float(sr))

    loud_a = np.interp(time_a, t_frames_a, rms_db_a)
    loud_b = np.interp(time_b, t_frames_b, rms_db_b)
    loud_delta = _safe_savgol(loud_b - loud_a, window=7, polyorder=2)
    loudness_hist = _compute_loudness_histogram(loud_a, loud_b)

    t_cent_a = np.arange(len(cent_a_raw)) * (hop_length / float(sr))
    t_cent_b = np.arange(len(cent_b_raw)) * (hop_length / float(sr))
    bright_a = np.interp(time_a, t_cent_a, cent_a_raw)
    bright_b = np.interp(time_b, t_cent_b, cent_b_raw)
    bright_delta = _safe_savgol(bright_b - bright_a, window=7, polyorder=2)

    onset_a_norm = onset_a / max(float(np.mean(onset_a)), 1e-6)
    onset_b_norm = onset_b / max(float(np.mean(onset_b)), 1e-6)
    t_on_a = np.arange(len(onset_a_norm)) * (hop_length / float(sr))
    t_on_b = np.arange(len(onset_b_norm)) * (hop_length / float(sr))
    art_delta = _safe_savgol(
        np.interp(time_b, t_on_b, onset_b_norm) - np.interp(time_a, t_on_a, onset_a_norm),
        window=7,
        polyorder=2,
    )

    t_p_a = np.arange(len(perc_curve_a)) * (hop_length / float(sr))
    t_p_b = np.arange(len(perc_curve_b)) * (hop_length / float(sr))
    hpss_delta = _safe_savgol(
        np.interp(time_b, t_p_b, perc_curve_b) - np.interp(time_a, t_p_a, perc_curve_a),
        window=7,
        polyorder=2,
    )

    band_meta = [
        ("sub_bass", "Sub-Bass / Warmth (<250 Hz)"),
        ("midrange", "Core Body (250–2000 Hz)"),
        ("presence", "Presence (2–6 kHz)"),
        ("brilliance", "Brilliance / Air (>6 kHz)"),
    ]
    band_balance = [
        BandBalanceEntry(
            band=key,
            label=label,
            pct_a=bands_a[key],
            pct_b=bands_b[key],
            delta_pct=round(bands_b[key] - bands_a[key], 1),
        )
        for key, label in band_meta
    ]

    # Build mask excluding repeat/plateau outliers, lead-in/out edges, and near-silence
    edge_margin = min(5.0, duration_a * 0.05) if duration_a > 12.0 else 0.0
    interior_mask = (time_a >= edge_margin) & (time_a <= duration_a - edge_margin)
    active_mask = (loud_a > -35.0) & (loud_b > -35.0)
    highlight_mask = valid_mask & interior_mask & active_mask
    if not np.any(highlight_mask):
        highlight_mask = valid_mask & interior_mask
    if not np.any(highlight_mask):
        highlight_mask = valid_mask

    stat_idx = highlight_mask if np.any(highlight_mask) else np.ones_like(time_a, dtype=bool)
    overall_tempo_ratio = (duration_a / duration_b * 100.0) if duration_b > 0 else 100.0

    summary = SummaryStats(
        duration_a_sec=round(duration_a, 2),
        duration_b_sec=round(duration_b, 2),
        overall_tempo_ratio_pct=round(overall_tempo_ratio, 1),
        mean_abs_tempo_diff_pct=round(float(np.mean(np.abs(tempo_ratio_pct[stat_idx] - 100.0))), 1),
        rubato_volatility_pct=round(float(np.std(tempo_ratio_pct[stat_idx])), 2),
        mean_loudness_delta_db=round(float(np.mean(loud_delta[stat_idx])), 2),
        max_abs_loudness_delta_db=round(float(np.max(np.abs(loud_delta[stat_idx]))), 2),
        dynamic_range_a_db=dr_a,
        dynamic_range_b_db=dr_b,
        crest_factor_a_db=crest_a,
        crest_factor_b_db=crest_b,
        mean_brightness_delta_hz=round(float(np.mean(bright_delta[stat_idx])), 1),
        mean_articulation_delta=round(float(np.mean(art_delta[stat_idx])), 3),
        percussive_ratio_a_pct=perc_pct_a,
        percussive_ratio_b_pct=perc_pct_b,
        silence_ratio_a_pct=silence_a,
        silence_ratio_b_pct=silence_b,
        tuning_offset_a_cents=_estimate_tuning_cents(y_a, sr=sr),
        tuning_offset_b_cents=_estimate_tuning_cents(y_b, sr=sr),
        repeat_flags_count=len(repeat_flags),
    )

    series = AnalysisSeries(
        time_a_sec=[round(float(x), 2) for x in time_a],
        time_b_sec=[round(float(x), 2) for x in time_b],
        time_drift_sec=[round(float(x), 2) for x in time_drift],
        tempo_ratio_pct=[round(float(x), 2) for x in tempo_ratio_pct],
        rubato_volatility_pct=[round(float(x), 2) for x in rubato_volatility],
        loudness_delta_db=[round(float(x), 2) for x in loud_delta],
        loudness_a_db=[round(float(x), 2) for x in loud_a],
        loudness_b_db=[round(float(x), 2) for x in loud_b],
        brightness_delta_hz=[round(float(x), 1) for x in bright_delta],
        brightness_a_hz=[round(float(x), 1) for x in bright_a],
        brightness_b_hz=[round(float(x), 1) for x in bright_b],
        articulation_delta=[round(float(x), 3) for x in art_delta],
        hpss_delta_pct=[round(float(x), 2) for x in hpss_delta],
    )

    highlights = _compute_highlights(
        time_a=time_a,
        time_b=time_b,
        tempo_ratio_pct=tempo_ratio_pct,
        loudness_delta_db=loud_delta,
        brightness_delta_hz=bright_delta,
        valid_mask=highlight_mask,
        label_a=label_a,
        label_b=label_b,
    )

    return time_a, time_b, series, summary, highlights, repeat_flags, band_balance, loudness_hist
