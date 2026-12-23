from typing import Literal, Optional

from pydantic import BaseModel

JobStatus = Literal["queued", "processing", "completed", "failed"]


class SubsonicTrack(BaseModel):
    id: str
    title: str
    artist: str = ""
    album: str = ""
    year: Optional[int] = None
    duration: Optional[int] = None
    suffix: str = ""
    bitRate: Optional[int] = None
    size: Optional[int] = None
    contentType: str = ""
    track: Optional[int] = None
    discNumber: Optional[int] = None
    score: Optional[float] = None


class SubsonicStatusResponse(BaseModel):
    configured: bool
    server_url: str
    username: str
    cached_tracks: int
    synced_at: Optional[float] = None


class SubsonicConnectRequest(BaseModel):
    url: str
    username: str
    password: str


class SubsonicConnectResponse(BaseModel):
    ok: bool
    server_url: str
    username: str
    server_version: Optional[str] = None
    cached_tracks: int
    synced_at: Optional[float] = None


class SubsonicSearchResponse(BaseModel):
    tracks: list[SubsonicTrack]
    total: int
    query: str
    synced_at: Optional[float] = None


class CompareSubsonicRequest(BaseModel):
    track_id_a: str
    track_id_b: str
    label_a: Optional[str] = None
    label_b: Optional[str] = None


class DivergenceHighlight(BaseModel):
    kind: Literal["tempo_faster", "tempo_slower", "louder", "quieter", "brightness"]
    time_a_sec: float
    time_b_sec: float
    value: float
    unit: str
    description: str


class KeySegment(BaseModel):
    start_sec: float
    end_sec: float
    key_a: str
    confidence_a: float
    key_b: str
    confidence_b: float


class RepeatFlag(BaseModel):
    start_a_sec: float
    end_a_sec: float
    start_b_sec: float
    end_b_sec: float
    kind: Literal["plateau", "jump"]
    avg_dt_ratio: float


class BandBalanceEntry(BaseModel):
    band: str
    label: str
    pct_a: float
    pct_b: float
    delta_pct: float


class StereoMetrics(BaseModel):
    is_stereo_a: bool
    is_stereo_b: bool
    width_a: Optional[float] = None
    width_b: Optional[float] = None
    reverb_decay_a_sec: Optional[float] = None
    reverb_decay_b_sec: Optional[float] = None


class SectionComparison(BaseModel):
    index: int
    label: str
    start_a_sec: float
    end_a_sec: float
    start_b_sec: float
    end_b_sec: float
    avg_tempo_ratio_pct: float
    avg_loudness_delta_db: float
    avg_brightness_delta_hz: float
    ritardando_delta_pct: float = 0.0
    dominant_key_a: str = "Unknown"
    dominant_key_b: str = "Unknown"


class LoudnessHistogram(BaseModel):
    bin_labels: list[str]
    pct_a: list[float]
    pct_b: list[float]


class SummaryStats(BaseModel):
    duration_a_sec: float
    duration_b_sec: float
    overall_tempo_ratio_pct: float
    mean_abs_tempo_diff_pct: float
    rubato_volatility_pct: float = 0.0
    mean_loudness_delta_db: float
    max_abs_loudness_delta_db: float
    dynamic_range_a_db: float = 0.0
    dynamic_range_b_db: float = 0.0
    crest_factor_a_db: float = 0.0
    crest_factor_b_db: float = 0.0
    mean_brightness_delta_hz: float
    mean_articulation_delta: float = 0.0
    percussive_ratio_a_pct: float = 0.0
    percussive_ratio_b_pct: float = 0.0
    silence_ratio_a_pct: float = 0.0
    silence_ratio_b_pct: float = 0.0
    tuning_offset_a_cents: Optional[float] = None
    tuning_offset_b_cents: Optional[float] = None
    key_match_pct: float = 0.0
    mean_key_confidence_a: float = 0.0
    mean_key_confidence_b: float = 0.0
    key_changes_a: int = 0
    key_changes_b: int = 0
    repeat_flags_count: int = 0


class AnalysisSeries(BaseModel):
    time_a_sec: list[float]
    time_b_sec: list[float]
    time_drift_sec: list[float] = []
    tempo_ratio_pct: list[float]
    rubato_volatility_pct: list[float] = []
    loudness_delta_db: list[float]
    loudness_a_db: list[float]
    loudness_b_db: list[float]
    brightness_delta_hz: list[float]
    brightness_a_hz: list[float]
    brightness_b_hz: list[float]
    articulation_delta: list[float] = []
    hpss_delta_pct: list[float] = []


class AnalysisResult(BaseModel):
    label_a: str
    label_b: str
    summary: SummaryStats
    series: AnalysisSeries
    key_timeline: list[KeySegment]
    highlights: list[DivergenceHighlight]
    repeat_flags: list[RepeatFlag]
    band_balance: list[BandBalanceEntry] = []
    loudness_histogram: Optional[LoudnessHistogram] = None
    stereo: Optional[StereoMetrics] = None
    sections: list[SectionComparison] = []
    listening_guide: str = ""


class CreateJobResponse(BaseModel):
    job_id: str
    status: JobStatus


class JobSummaryItem(BaseModel):
    job_id: str
    status: JobStatus
    stage: str
    progress: int
    label_a: str
    label_b: str
    created_at: float
    has_result: bool = False


class JobResponse(BaseModel):
    job_id: str
    status: JobStatus
    stage: str
    progress: int
    error: Optional[str] = None
    label_a: str
    label_b: str
    created_at: float
    result: Optional[AnalysisResult] = None
