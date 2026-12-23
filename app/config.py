import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
STATIC_DIR = Path(__file__).resolve().parent / "static"

# Subsonic server configuration
SUBSONIC_URL = os.getenv("SUBSONIC_URL", "").rstrip("/")
SUBSONIC_USER = os.getenv("SUBSONIC_USER", "")
SUBSONIC_PASSWORD = os.getenv("SUBSONIC_PASSWORD", "")
SUBSONIC_API_VERSION = os.getenv("SUBSONIC_API_VERSION", "1.16.1")
SUBSONIC_CLIENT = os.getenv("SUBSONIC_CLIENT", "classical-compare")
SUBSONIC_CACHE_PATH = DATA_DIR / "subsonic_cache.json"

# Audio & feature extraction parameters
SR = 22050
# Use a power-of-2 hop length so librosa.cqt enables recursive octave downsampling
# (odd hop lengths like 441 disable downsampling and can OOM on long recordings).
HOP_LENGTH = 512  # ~43.07 Hz feature rate at 22050 Hz
FEATURE_RATE = SR / HOP_LENGTH
ANALYSIS_GRID_SEC = 1.0

# DTW alignment parameters
MRMSDTW_STEP_WEIGHTS = [1.5, 1.5, 2.0]

# Key tracking parameters (Krumhansl-Schmuckler)
KEY_WINDOW_SEC = 25.0
KEY_HOP_SEC = 5.0

# Repeat / plateau detection thresholds for dt_b / dt_a
REPEAT_LOW_THRESHOLD = 0.05
REPEAT_HIGH_THRESHOLD = 3.0

# Upload / download constraints
ALLOWED_EXTENSIONS = {".mp3", ".m4a", ".flac", ".ogg", ".wav", ".aac", ".opus"}
MAX_FILE_SIZE_BYTES = 100 * 1024 * 1024  # 100 MB per file

# Cleanup policy
JOB_TTL_SECONDS = 24 * 3600  # 24 hours
