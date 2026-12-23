import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import librosa
import numpy as np

from app.config import ALLOWED_EXTENSIONS, JOB_TTL_SECONDS, SR


def validate_upload_filename(filename: str | None) -> str:
    """Validate upload filename extension against whitelist and return lowercase suffix."""
    if not filename:
        raise ValueError("Missing filename.")
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise ValueError(f"Unsupported file type '{suffix or 'unknown'}'. Allowed types: {allowed}.")
    return suffix


def _decode_with_ffmpeg(path: Path, sr: int) -> np.ndarray:
    """Decode audio to mono WAV at target sample rate using ffmpeg, then load via librosa."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError(
            f"Failed to decode '{path.name}' directly and 'ffmpeg' is not installed on PATH. "
            "Install ffmpeg (e.g. 'sudo apt install ffmpeg' or 'sudo dnf install ffmpeg') for .m4a/AAC support."
        )

    fd, tmp_wav = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        cmd = [
            ffmpeg_bin,
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-ac",
            "1",
            "-ar",
            str(sr),
            "-f",
            "wav",
            tmp_wav,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(
                f"ffmpeg failed to decode '{path.name}': {proc.stderr.strip() or 'unknown error'}"
            )
        y, _ = librosa.load(tmp_wav, sr=sr, mono=True)
        return y.astype(np.float32, copy=False)
    finally:
        if os.path.exists(tmp_wav):
            os.unlink(tmp_wav)


def load_audio(path: Path, sr: int = SR) -> np.ndarray:
    """Load mono audio resampled to `sr`, falling back to ffmpeg for tricky containers."""
    if not path.exists():
        raise FileNotFoundError(f"Audio file not found: {path}")

    try:
        y, _ = librosa.load(str(path), sr=sr, mono=True)
        if y.size == 0:
            raise ValueError("Decoded audio buffer is empty.")
        return y.astype(np.float32, copy=False)
    except Exception as direct_err:
        try:
            y = _decode_with_ffmpeg(path, sr=sr)
            if y.size == 0:
                raise ValueError("Decoded audio buffer is empty.")
            return y
        except Exception as ffmpeg_err:
            raise RuntimeError(
                f"Unable to load audio '{path.name}'. Direct error: {direct_err}. "
                f"Fallback error: {ffmpeg_err}"
            ) from ffmpeg_err


def _estimate_reverb_decay_sec(y_mono: np.ndarray, sr: int) -> float | None:
    """Approximate effective decay/reverb time (RT60-like, in seconds) from RMS drops."""
    try:
        hop = 256
        rms = librosa.feature.rms(y=y_mono, frame_length=1024, hop_length=hop)[0]
        if rms.size < 20:
            return None
        db = 20.0 * np.log10(np.maximum(rms, 1e-8))
        # Find sharp negative decay runs after local peaks
        dt = hop / float(sr)
        slopes = np.diff(db) / dt  # dB/s
        active = db[:-1] > (np.max(db) - 35.0)
        decay_slopes = slopes[active & (slopes < -4.0) & (slopes > -120.0)]
        if decay_slopes.size < 10:
            return None
        # Median decay rate projected to 60 dB drop (RT60 equivalent)
        median_rate = float(np.median(np.abs(decay_slopes)))
        if median_rate <= 0.1:
            return None
        rt60 = 60.0 / median_rate
        return round(min(max(rt60, 0.2), 10.0), 2)
    except Exception:
        return None


def analyze_stereo_and_reverb(
    path: Path,
    sr: int = 11025,
    max_duration_sec: float = 90.0,
) -> tuple[bool, float | None, float | None]:
    """Load a lightweight stereo snippet to estimate stereo width and reverb decay.

    Returns (is_stereo, width_0_to_1, reverb_decay_sec).
    """
    if not path.exists():
        return False, None, None
    try:
        y, _ = librosa.load(str(path), sr=sr, mono=False, duration=max_duration_sec)
        if y.ndim == 2 and y.shape[0] >= 2:
            left = y[0]
            right = y[1]
            # Check if channels are effectively identical (dual-mono)
            std_l = float(np.std(left))
            std_r = float(np.std(right))
            if std_l < 1e-6 or std_r < 1e-6:
                is_stereo = False
                width = 0.0
            else:
                corr = float(np.corrcoef(left, right)[0, 1])
                if not np.isfinite(corr):
                    corr = 1.0
                is_stereo = corr < 0.995
                width = round(max(0.0, min(1.0, (1.0 - corr) / 2.0 * 2.0)), 3)
                # Map corr=1 -> 0.0 (mono), corr=0 -> 1.0 (wide stereo)
                width = round(max(0.0, min(1.0, 1.0 - corr)), 3)
            mono = 0.5 * (left + right)
        else:
            is_stereo = False
            width = 0.0
            mono = y if y.ndim == 1 else y[0]
        reverb = _estimate_reverb_decay_sec(mono, sr=sr)
        return is_stereo, width, reverb
    except Exception:
        return False, None, None


def cleanup_old_jobs(data_dir: Path, max_age_seconds: int = JOB_TTL_SECONDS) -> int:
    """Remove job directories in `data_dir` older than `max_age_seconds`."""
    if not data_dir.exists():
        return 0
    now = time.time()
    removed = 0
    for child in data_dir.iterdir():
        if not child.is_dir():
            continue
        try:
            age = now - child.stat().st_mtime
            if age > max_age_seconds:
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed
