import gc
import json
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from app.analysis.aligner import align_recordings, extract_chroma_cqt
from app.analysis.audio_io import analyze_stereo_and_reverb, cleanup_old_jobs, load_audio
from app.analysis.features import compute_aligned_features
from app.analysis.guide import build_listening_guide
from app.analysis.key_tracker import track_keys
from app.analysis.structure import segment_and_compare_structure, summarize_key_stability
from app.config import DATA_DIR, FEATURE_RATE, HOP_LENGTH, JOB_TTL_SECONDS, SR
from app.schemas import AnalysisResult, JobResponse, JobStatus, JobSummaryItem, StereoMetrics
from app.subsonic import SubsonicClient


class JobRecord:
    def __init__(
        self,
        job_id: str,
        label_a: str,
        label_b: str,
        job_dir: Path,
        path_a: Optional[Path] = None,
        path_b: Optional[Path] = None,
        track_id_a: Optional[str] = None,
        track_id_b: Optional[str] = None,
    ) -> None:
        self.job_id = job_id
        self.label_a = label_a
        self.label_b = label_b
        self.job_dir = job_dir
        self.path_a = path_a
        self.path_b = path_b
        self.track_id_a = track_id_a
        self.track_id_b = track_id_b
        self.status: JobStatus = "queued"
        self.stage: str = "Queued for analysis"
        self.progress: int = 0
        self.error: Optional[str] = None
        self.created_at: float = time.time()
        self.result: Optional[AnalysisResult] = None

    def to_response(self) -> JobResponse:
        return JobResponse(
            job_id=self.job_id,
            status=self.status,
            stage=self.stage,
            progress=self.progress,
            error=self.error,
            label_a=self.label_a,
            label_b=self.label_b,
            created_at=self.created_at,
            result=self.result,
        )


class JobManager:
    """Thread-safe job store backed by JSON persistence under DATA_DIR."""

    def __init__(
        self,
        data_dir: Path = DATA_DIR,
        subsonic_client: Optional[SubsonicClient] = None,
        max_workers: int = 2,
    ) -> None:
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.subsonic = subsonic_client
        self._lock = threading.Lock()
        self._jobs: dict[str, JobRecord] = {}
        self._executor = ThreadPoolExecutor(max_workers=max_workers)
        self._load_existing_jobs()

    def _result_file(self, job_id: str) -> Path:
        return self.data_dir / job_id / "result.json"

    def _meta_file(self, job_id: str) -> Path:
        return self.data_dir / job_id / "meta.json"

    def _load_existing_jobs(self) -> None:
        cleanup_old_jobs(self.data_dir, max_age_seconds=JOB_TTL_SECONDS)
        for child in self.data_dir.iterdir():
            if not child.is_dir():
                continue
            meta_path = child / "meta.json"
            if not meta_path.exists():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                rec = JobRecord(
                    job_id=meta["job_id"],
                    label_a=meta.get("label_a", "Recording A"),
                    label_b=meta.get("label_b", "Recording B"),
                    job_dir=child,
                    path_a=Path(meta["path_a"]) if meta.get("path_a") else None,
                    path_b=Path(meta["path_b"]) if meta.get("path_b") else None,
                    track_id_a=meta.get("track_id_a"),
                    track_id_b=meta.get("track_id_b"),
                )
                rec.status = meta.get("status", "failed")
                rec.stage = meta.get("stage", "")
                rec.progress = int(meta.get("progress", 0))
                rec.error = meta.get("error")
                rec.created_at = float(meta.get("created_at", child.stat().st_mtime))
                result_path = child / "result.json"
                if result_path.exists():
                    rec.result = AnalysisResult.model_validate_json(
                        result_path.read_text(encoding="utf-8")
                    )
                elif rec.status in ("queued", "processing"):
                    # Mark stale jobs interrupted by a previous server crash/reload
                    rec.status = "failed"
                    rec.stage = "Interrupted"
                    rec.error = "Previous server process stopped before analysis finished. Please re-run this comparison."
                    self._persist_meta(rec)
                self._jobs[rec.job_id] = rec
            except Exception:
                continue

    def _persist_meta(self, rec: JobRecord) -> None:
        rec.job_dir.mkdir(parents=True, exist_ok=True)
        meta = {
            "job_id": rec.job_id,
            "label_a": rec.label_a,
            "label_b": rec.label_b,
            "path_a": str(rec.path_a) if rec.path_a else None,
            "path_b": str(rec.path_b) if rec.path_b else None,
            "track_id_a": rec.track_id_a,
            "track_id_b": rec.track_id_b,
            "status": rec.status,
            "stage": rec.stage,
            "progress": rec.progress,
            "error": rec.error,
            "created_at": rec.created_at,
        }
        self._meta_file(rec.job_id).write_text(json.dumps(meta, indent=2), encoding="utf-8")

    def create_subsonic_job(
        self,
        track_id_a: str,
        track_id_b: str,
        label_a: str,
        label_b: str,
    ) -> str:
        job_id = uuid.uuid4().hex[:12]
        job_dir = self.data_dir / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        rec = JobRecord(
            job_id=job_id,
            label_a=label_a.strip() or "Recording A",
            label_b=label_b.strip() or "Recording B",
            job_dir=job_dir,
            track_id_a=track_id_a,
            track_id_b=track_id_b,
        )
        with self._lock:
            self._jobs[job_id] = rec
            self._persist_meta(rec)
        return job_id

    def submit(self, job_id: str) -> None:
        self._executor.submit(self._run_job, job_id)

    def _update(
        self,
        job_id: str,
        *,
        status: Optional[JobStatus] = None,
        stage: Optional[str] = None,
        progress: Optional[int] = None,
        error: Optional[str] = None,
        path_a: Optional[Path] = None,
        path_b: Optional[Path] = None,
        result: Optional[AnalysisResult] = None,
    ) -> None:
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is None:
                return
            if status is not None:
                rec.status = status
            if stage is not None:
                rec.stage = stage
            if progress is not None:
                rec.progress = progress
            if error is not None:
                rec.error = error
            if path_a is not None:
                rec.path_a = path_a
            if path_b is not None:
                rec.path_b = path_b
            if result is not None:
                rec.result = result
                self._result_file(job_id).write_text(result.model_dump_json(), encoding="utf-8")
            self._persist_meta(rec)

    def _run_job(self, job_id: str) -> None:
        rec = self._jobs.get(job_id)
        if rec is None:
            return
        try:
            path_a = rec.path_a
            path_b = rec.path_b

            if (path_a is None or not path_a.exists()) or (path_b is None or not path_b.exists()):
                if not self.subsonic or not rec.track_id_a or not rec.track_id_b:
                    raise RuntimeError("Missing Subsonic track IDs or client configuration.")
                self._update(
                    job_id,
                    status="processing",
                    stage="Downloading tracks from Subsonic",
                    progress=8,
                )
                path_a = self.subsonic.download_track(rec.track_id_a, rec.job_dir, "file_a")
                self._update(
                    job_id,
                    path_a=path_a,
                    stage="Downloading Recording B from Subsonic",
                    progress=14,
                )
                path_b = self.subsonic.download_track(rec.track_id_b, rec.job_dir, "file_b")
                self._update(job_id, path_b=path_b)

            self._update(job_id, status="processing", stage="Decoding audio files", progress=20)
            y_a = load_audio(path_a, sr=SR)
            y_b = load_audio(path_b, sr=SR)

            self._update(job_id, stage="Extracting chroma CQT features", progress=36)
            chroma_a = extract_chroma_cqt(y_a, sr=SR, hop_length=HOP_LENGTH)
            chroma_b = extract_chroma_cqt(y_b, sr=SR, hop_length=HOP_LENGTH)

            self._update(job_id, stage="Aligning recordings with MrMsDTW", progress=58)
            wp = align_recordings(chroma_a, chroma_b, feature_rate=FEATURE_RATE)

            self._update(job_id, stage="Computing tempo, dynamics, bands & articulation", progress=72)
            (
                time_a,
                time_b,
                series,
                summary,
                highlights,
                repeat_flags,
                band_balance,
                loudness_histogram,
            ) = compute_aligned_features(
                y_a=y_a,
                y_b=y_b,
                wp=wp,
                label_a=rec.label_a,
                label_b=rec.label_b,
                sr=SR,
                hop_length=HOP_LENGTH,
            )
            del y_a, y_b, wp
            gc.collect()

            self._update(job_id, stage="Estimating key timeline & formal structure", progress=84)
            key_timeline = track_keys(
                chroma_a=chroma_a,
                chroma_b=chroma_b,
                time_a_grid=time_a,
                time_b_grid=time_b,
                feature_rate=FEATURE_RATE,
            )
            match_pct, conf_a, conf_b, ch_a, ch_b = summarize_key_stability(key_timeline)
            summary.key_match_pct = match_pct
            summary.mean_key_confidence_a = conf_a
            summary.mean_key_confidence_b = conf_b
            summary.key_changes_a = ch_a
            summary.key_changes_b = ch_b

            sections = segment_and_compare_structure(
                chroma_a=chroma_a,
                time_a=time_a,
                time_b=time_b,
                series=series,
                key_timeline=key_timeline,
                feature_rate=FEATURE_RATE,
            )

            self._update(job_id, stage="Analyzing stereo width, reverb & listening guide", progress=94)
            is_st_a, width_a, rev_a = analyze_stereo_and_reverb(path_a)
            is_st_b, width_b, rev_b = analyze_stereo_and_reverb(path_b)
            stereo = StereoMetrics(
                is_stereo_a=is_st_a,
                is_stereo_b=is_st_b,
                width_a=width_a,
                width_b=width_b,
                reverb_decay_a_sec=rev_a,
                reverb_decay_b_sec=rev_b,
            )

            result = AnalysisResult(
                label_a=rec.label_a,
                label_b=rec.label_b,
                summary=summary,
                series=series,
                key_timeline=key_timeline,
                highlights=highlights,
                repeat_flags=repeat_flags,
                band_balance=band_balance,
                loudness_histogram=loudness_histogram,
                stereo=stereo,
                sections=sections,
            )
            result.listening_guide = build_listening_guide(result)
            self._update(
                job_id,
                status="completed",
                stage="Analysis complete",
                progress=100,
                result=result,
            )
        except Exception as exc:
            self._update(
                job_id,
                status="failed",
                stage="Failed",
                error=str(exc),
            )

    def list_jobs(self, limit: int = 20) -> list[JobSummaryItem]:
        with self._lock:
            records = sorted(self._jobs.values(), key=lambda r: r.created_at, reverse=True)
            return [
                JobSummaryItem(
                    job_id=r.job_id,
                    status=r.status,
                    stage=r.stage,
                    progress=r.progress,
                    label_a=r.label_a,
                    label_b=r.label_b,
                    created_at=r.created_at,
                    has_result=r.result is not None,
                )
                for r in records[:limit]
            ]

    def get_job(self, job_id: str) -> Optional[JobResponse]:
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is None:
                return None
            return rec.to_response()

    def get_audio_path(self, job_id: str, side: str) -> Optional[Path]:
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is None:
                return None
            path = rec.path_a if side == "a" else rec.path_b
            return path if path and path.exists() else None

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            rec = self._jobs.pop(job_id, None)
            if rec is None:
                return False
            shutil.rmtree(rec.job_dir, ignore_errors=True)
            return True

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False)
