import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.analysis.aligner import align_recordings, extract_chroma_cqt
from app.analysis.audio_io import validate_upload_filename
from app.analysis.features import compute_aligned_features
from app.analysis.key_tracker import estimate_key, track_keys
from app.config import FEATURE_RATE, HOP_LENGTH, SR
from app.main import app


def _synth_chord_sequence(
    chords_hz: list[tuple[float, ...]],
    chord_duration_sec: float,
    sr: int = SR,
    amplitude: float = 0.25,
) -> np.ndarray:
    """Generate a smooth synthetic progression of chords for alignment/key tests."""
    chunks = []
    n_samples = int(sr * chord_duration_sec)
    t = np.arange(n_samples, dtype=np.float64) / sr
    # Gentle fade in/out to avoid clicks
    fade = min(int(0.05 * sr), n_samples // 4)
    env = np.ones(n_samples, dtype=np.float64)
    if fade > 0:
        env[:fade] = np.linspace(0.0, 1.0, fade)
        env[-fade:] = np.linspace(1.0, 0.0, fade)

    for freqs in chords_hz:
        sig = np.zeros(n_samples, dtype=np.float64)
        for f in freqs:
            sig += np.sin(2.0 * np.pi * f * t)
        sig = (sig / max(len(freqs), 1)) * amplitude * env
        chunks.append(sig)
    return np.concatenate(chunks).astype(np.float32)


def test_validate_upload_filename() -> None:
    assert validate_upload_filename("mahler.MP3") == ".mp3"
    assert validate_upload_filename("adagietto.m4a") == ".m4a"
    assert validate_upload_filename("symphony.flac") == ".flac"
    with pytest.raises(ValueError):
        validate_upload_filename("notes.txt")
    with pytest.raises(ValueError):
        validate_upload_filename("")


def test_estimate_key_c_major_and_a_minor() -> None:
    # C major triad chroma emphasis (C, E, G)
    c_major = np.array([1.0, 0.0, 0.3, 0.0, 0.9, 0.3, 0.0, 0.9, 0.0, 0.2, 0.0, 0.3])
    key_c, conf_c = estimate_key(c_major)
    assert key_c == "C major"
    assert conf_c > 0.7

    # A minor triad chroma emphasis (A, C, E)
    a_minor = np.array([0.8, 0.0, 0.3, 0.0, 0.9, 0.3, 0.0, 0.3, 0.0, 1.0, 0.0, 0.2])
    key_a, conf_a = estimate_key(a_minor)
    assert key_a == "A minor"
    assert conf_a > 0.7


def test_mrmsdtw_alignment_and_tempo_ratio_sign() -> None:
    # I - IV - V - I progression in C major
    chords = [
        (261.63, 329.63, 392.00),  # C
        (349.23, 440.00, 523.25),  # F
        (392.00, 493.88, 587.33),  # G
        (261.63, 329.63, 392.00),  # C
        (293.66, 349.23, 440.00),  # Dm
        (392.00, 493.88, 587.33),  # G
        (261.63, 329.63, 392.00),  # C
    ]
    # Recording A: 2.0s per chord (14s total)
    # Recording B: 1.5s per chord (10.5s total -> ~133% faster than A)
    y_a = _synth_chord_sequence(chords, chord_duration_sec=2.0)
    y_b = _synth_chord_sequence(chords, chord_duration_sec=1.5)

    chroma_a = extract_chroma_cqt(y_a, sr=SR, hop_length=HOP_LENGTH)
    chroma_b = extract_chroma_cqt(y_b, sr=SR, hop_length=HOP_LENGTH)

    wp = align_recordings(chroma_a, chroma_b, feature_rate=FEATURE_RATE)
    assert wp.shape[0] == 2
    assert wp.shape[1] > 50

    time_a, time_b, series, summary, highlights, _, band_balance, loudness_hist = compute_aligned_features(
        y_a=y_a,
        y_b=y_b,
        wp=wp,
        label_a="Slow A",
        label_b="Fast B",
        sr=SR,
        hop_length=HOP_LENGTH,
    )

    assert len(time_a) == len(time_b) == len(series.tempo_ratio_pct)
    assert len(series.time_drift_sec) == len(time_a)
    assert len(series.rubato_volatility_pct) == len(time_a)
    assert len(series.hpss_delta_pct) == len(time_a)
    assert len(band_balance) == 4
    assert len(loudness_hist.bin_labels) == 10
    assert summary.overall_tempo_ratio_pct > 120.0
    # Median tempo ratio across the aligned track should show B is faster than A
    assert float(np.median(series.tempo_ratio_pct)) > 110.0

    # Key tracker should detect C major for the progression
    keys = track_keys(chroma_a, chroma_b, time_a, time_b, feature_rate=FEATURE_RATE, window_sec=14.0, hop_sec=5.0)
    assert len(keys) >= 1
    assert keys[0].key_a == "C major"
    assert keys[0].key_b == "C major"
    assert isinstance(highlights, list)


def test_api_smoke_endpoints() -> None:
    client = TestClient(app)

    res_home = client.get("/")
    assert res_home.status_code == 200
    assert "Classical Music Version Comparator" in res_home.text

    res_missing = client.get("/api/jobs/doesnotexist")
    assert res_missing.status_code == 404

    res_jobs = client.get("/api/jobs")
    assert res_jobs.status_code == 200
    assert isinstance(res_jobs.json(), list)

    res_overlay = client.get("/api/audio/doesnotexist/overlay?start_a=0&start_b=0&duration=8&mode=mix")
    assert res_overlay.status_code == 404

    res_status = client.get("/api/subsonic/status")
    assert res_status.status_code == 200
    assert "server_url" in res_status.json()

    res_compare = client.post(
        "/api/compare",
        json={"track_id_a": "1", "track_id_b": "1"},
    )
    assert res_compare.status_code == 400
