import io
import mimetypes
from contextlib import asynccontextmanager
from typing import Literal

import httpx
import librosa
import numpy as np
import soundfile as sf
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.analysis.audio_io import cleanup_old_jobs
from app.config import DATA_DIR, JOB_TTL_SECONDS, STATIC_DIR
from app.jobs import JobManager
from app.schemas import (
    CompareSubsonicRequest,
    CreateJobResponse,
    JobResponse,
    JobSummaryItem,
    SubsonicConnectRequest,
    SubsonicConnectResponse,
    SubsonicSearchResponse,
    SubsonicStatusResponse,
    SubsonicTrack,
)
from app.subsonic import SubsonicClient, SubsonicError, format_track_label

subsonic_client = SubsonicClient()
job_manager = JobManager(data_dir=DATA_DIR, subsonic_client=subsonic_client)


@asynccontextmanager
async def lifespan(_: FastAPI):
    cleanup_old_jobs(DATA_DIR, max_age_seconds=JOB_TTL_SECONDS)
    yield
    job_manager.shutdown()


app = FastAPI(
    title="Classical Music Version Comparator",
    description="Connect to Subsonic, pick matching recordings, and compare them with MrMsDTW.",
    version="0.2.0",
    lifespan=lifespan,
)

STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_AUDIO_MIME_TYPES = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".opus": "audio/opus",
    ".wav": "audio/wav",
}


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


# --- Subsonic endpoints ---


@app.get("/api/subsonic/status", response_model=SubsonicStatusResponse)
async def subsonic_status() -> SubsonicStatusResponse:
    return SubsonicStatusResponse(
        configured=subsonic_client.configured,
        server_url=subsonic_client.url,
        username=subsonic_client.username,
        cached_tracks=subsonic_client.cached_count,
        synced_at=subsonic_client.synced_at,
    )


@app.post("/api/subsonic/connect", response_model=SubsonicConnectResponse)
def subsonic_connect(payload: SubsonicConnectRequest) -> SubsonicConnectResponse:
    if not payload.url.strip() or not payload.username.strip() or not payload.password:
        raise HTTPException(
            status_code=400,
            detail="Server URL, username, and password are required.",
        )

    subsonic_client.configure(
        url=payload.url.strip(),
        username=payload.username.strip(),
        password=payload.password,
    )
    try:
        version = subsonic_client.ping()
    except SubsonicError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return SubsonicConnectResponse(
        ok=True,
        server_url=subsonic_client.url,
        username=subsonic_client.username,
        server_version=version,
        cached_tracks=subsonic_client.cached_count,
        synced_at=subsonic_client.synced_at,
    )


@app.post("/api/subsonic/sync", response_model=SubsonicStatusResponse)
def subsonic_sync() -> SubsonicStatusResponse:
    if not subsonic_client.configured:
        raise HTTPException(
            status_code=400,
            detail="Subsonic credentials are not configured. Connect first or set .env values.",
        )
    try:
        subsonic_client.sync_library()
    except SubsonicError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return SubsonicStatusResponse(
        configured=subsonic_client.configured,
        server_url=subsonic_client.url,
        username=subsonic_client.username,
        cached_tracks=subsonic_client.cached_count,
        synced_at=subsonic_client.synced_at,
    )


@app.get("/api/subsonic/tracks", response_model=SubsonicSearchResponse)
def subsonic_search_tracks(
    q: str = Query("", description="Search cached tracks by title, artist, album, or year"),
    limit: int = Query(100, ge=1, le=500),
) -> SubsonicSearchResponse:
    tracks, total = subsonic_client.search_tracks(query=q, limit=limit)
    return SubsonicSearchResponse(
        tracks=tracks,
        total=total,
        query=q,
        synced_at=subsonic_client.synced_at,
    )


@app.get("/api/subsonic/tracks/{track_id}/matches", response_model=list[SubsonicTrack])
def subsonic_matching_versions(
    track_id: str,
    limit: int = Query(50, ge=1, le=200),
) -> list[SubsonicTrack]:
    if subsonic_client.get_track(track_id) is None:
        raise HTTPException(status_code=404, detail="Track not found in local cache.")
    return subsonic_client.find_matching_versions(track_id=track_id, limit=limit)


@app.get("/api/subsonic/stream/{track_id}")
async def subsonic_stream_preview(track_id: str, request: Request) -> StreamingResponse:
    if not subsonic_client.configured:
        raise HTTPException(
            status_code=400,
            detail="Subsonic server is not configured. Connect with your credentials first.",
        )

    stream_url, params = subsonic_client.build_stream_url(track_id)
    forward_headers: dict[str, str] = {}
    range_header = request.headers.get("range")
    if range_header:
        forward_headers["Range"] = range_header

    client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=None), follow_redirects=True)
    req = client.build_request("GET", stream_url, params=params, headers=forward_headers)
    try:
        upstream = await client.send(req, stream=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        raise HTTPException(status_code=502, detail=f"Failed to stream from Subsonic: {exc}") from exc

    if upstream.status_code >= 400:
        await upstream.aclose()
        await client.aclose()
        raise HTTPException(status_code=upstream.status_code, detail="Subsonic rejected stream request.")

    track = subsonic_client.get_track(track_id)
    fallback_ctype = _AUDIO_MIME_TYPES.get(f".{track.suffix}", "audio/mpeg") if track else "audio/mpeg"
    resp_headers: dict[str, str] = {"Accept-Ranges": "bytes"}
    for h in ("content-length", "content-range", "accept-ranges"):
        if h in upstream.headers:
            resp_headers[h.title()] = upstream.headers[h]
    media_type = upstream.headers.get("content-type", "").split(";")[0].strip() or fallback_ctype

    async def body_iter():
        try:
            async for chunk in upstream.aiter_bytes(chunk_size=65536):
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        body_iter(),
        status_code=upstream.status_code,
        media_type=media_type,
        headers=resp_headers,
    )


# --- Comparison job endpoints ---


@app.post("/api/compare", response_model=CreateJobResponse, status_code=202)
def compare_tracks(
    payload: CompareSubsonicRequest,
    background_tasks: BackgroundTasks,
) -> CreateJobResponse:
    if not subsonic_client.configured:
        raise HTTPException(
            status_code=400,
            detail="Subsonic server is not configured. Connect with your credentials first.",
        )
    if payload.track_id_a == payload.track_id_b:
        raise HTTPException(
            status_code=400,
            detail="Please choose two different recordings to compare.",
        )

    track_a = subsonic_client.get_track(payload.track_id_a)
    track_b = subsonic_client.get_track(payload.track_id_b)
    if track_a is None or track_b is None:
        raise HTTPException(
            status_code=404,
            detail="One or both selected tracks were not found in the local cache. Try refreshing the cache.",
        )

    label_a = (payload.label_a or "").strip() or format_track_label(track_a)
    label_b = (payload.label_b or "").strip() or format_track_label(track_b)

    job_id = job_manager.create_subsonic_job(
        track_id_a=track_a.id,
        track_id_b=track_b.id,
        label_a=label_a,
        label_b=label_b,
    )
    background_tasks.add_task(job_manager.submit, job_id)
    return CreateJobResponse(job_id=job_id, status="queued")


@app.get("/api/jobs", response_model=list[JobSummaryItem])
async def list_recent_jobs(limit: int = Query(20, ge=1, le=100)) -> list[JobSummaryItem]:
    return job_manager.list_jobs(limit=limit)


@app.get("/api/jobs/{job_id}", response_model=JobResponse)
async def get_job_status(job_id: str) -> JobResponse:
    job = job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return job


@app.get("/api/audio/{job_id}/overlay")
def stream_time_stretched_overlay(
    job_id: str,
    request: Request,
    start_a: float = Query(..., ge=0.0),
    start_b: float = Query(..., ge=0.0),
    duration: float = Query(8.0, ge=2.0, le=20.0),
    mode: Literal["mix", "b_matched"] = Query("mix"),
) -> Response:
    """Return a tempo-matched 16-bit PCM WAV snippet (A left, tempo-matched B right)."""
    job = job_manager.get_job(job_id)
    if job is None or job.result is None:
        raise HTTPException(status_code=404, detail="Completed job not found.")

    path_a = job_manager.get_audio_path(job_id, "a")
    path_b = job_manager.get_audio_path(job_id, "b")
    if path_a is None or path_b is None:
        raise HTTPException(status_code=404, detail="Audio files not found for job.")

    series = job.result.series
    time_a = np.asarray(series.time_a_sec, dtype=np.float64)
    time_b = np.asarray(series.time_b_sec, dtype=np.float64)
    if time_a.size < 2:
        raise HTTPException(status_code=400, detail="Insufficient alignment data.")

    # Compute local duration of B corresponding to [start_a, start_a + duration] on A
    end_a = start_a + duration
    mapped_start_b = float(np.interp(start_a, time_a, time_b))
    mapped_end_b = float(np.interp(end_a, time_a, time_b))
    dur_b = max(1.0, mapped_end_b - mapped_start_b)
    # librosa.effects.time_stretch rate > 1 speeds up, rate < 1 slows down
    rate = float(np.clip(dur_b / duration, 0.5, 2.0))

    sr_out = 22050
    try:
        y_b, _ = librosa.load(str(path_b), sr=sr_out, mono=True, offset=start_b, duration=dur_b)
        if y_b.size == 0:
            raise HTTPException(status_code=404, detail="Requested snippet is out of range for B.")
        y_b_stretched = librosa.effects.time_stretch(y_b.astype(np.float32), rate=rate)

        target_len = int(round(duration * sr_out))
        if len(y_b_stretched) > target_len:
            y_b_stretched = y_b_stretched[:target_len]
        elif len(y_b_stretched) < target_len:
            y_b_stretched = np.pad(y_b_stretched, (0, target_len - len(y_b_stretched)))

        if mode == "mix":
            y_a, _ = librosa.load(str(path_a), sr=sr_out, mono=True, offset=start_a, duration=duration)
            if len(y_a) > target_len:
                y_a = y_a[:target_len]
            elif len(y_a) < target_len:
                y_a = np.pad(y_a, (0, target_len - len(y_a)))
            peak = max(float(np.max(np.abs(y_a))), float(np.max(np.abs(y_b_stretched))), 1e-6)
            out_audio = np.stack([y_a / peak * 0.9, y_b_stretched / peak * 0.9], axis=1).astype(np.float32)
        else:
            peak = max(float(np.max(np.abs(y_b_stretched))), 1e-6)
            out_audio = (y_b_stretched / peak * 0.9).astype(np.float32)

        buf = io.BytesIO()
        sf.write(buf, out_audio, sr_out, format="WAV", subtype="PCM_16")
        wav_bytes = buf.getvalue()
        total_len = len(wav_bytes)

        range_header = request.headers.get("range")
        if range_header and range_header.startswith("bytes="):
            spec = range_header.replace("bytes=", "").split(",")[0].strip()
            start_str, _, end_str = spec.partition("-")
            start = int(start_str) if start_str else 0
            end = int(end_str) if end_str else total_len - 1
            start = max(0, min(start, total_len - 1))
            end = max(start, min(end, total_len - 1))
            chunk = wav_bytes[start : end + 1]
            return Response(
                content=chunk,
                status_code=206,
                media_type="audio/wav",
                headers={
                    "Accept-Ranges": "bytes",
                    "Content-Range": f"bytes {start}-{end}/{total_len}",
                    "Content-Length": str(len(chunk)),
                },
            )

        return Response(
            content=wav_bytes,
            media_type="audio/wav",
            headers={
                "Accept-Ranges": "bytes",
                "Content-Length": str(total_len),
            },
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Overlay synthesis failed: {exc}") from exc


@app.get("/api/audio/{job_id}/{side}")
async def stream_audio(job_id: str, side: Literal["a", "b"]) -> FileResponse:
    audio_path = job_manager.get_audio_path(job_id, side)
    if audio_path is None:
        raise HTTPException(status_code=404, detail="Audio file not found.")

    suffix = audio_path.suffix.lower()
    media_type = _AUDIO_MIME_TYPES.get(
        suffix,
        mimetypes.guess_type(audio_path.name)[0] or "application/octet-stream",
    )
    return FileResponse(path=str(audio_path), media_type=media_type, filename=audio_path.name)


@app.get("/api/jobs/{job_id}/export-llm")
def export_job_for_llm(job_id: str) -> Response:
    """Export a compact, LLM-ready JSON summary (excludes bulky per-second raw arrays)."""
    import json

    job = job_manager.get_job(job_id)
    if job is None or job.result is None:
        raise HTTPException(status_code=404, detail="Completed job not found.")

    r = job.result
    payload = {
        "task": (
            "You are a classical music critic and recording engineer. Compare Recording A and "
            "Recording B using the synchronized audio analysis below. Explain the most notable "
            "differences in tempo/rubato, phrasing, articulation, dynamics, tonal color, stereo "
            "staging, and key structure, citing specific timestamps."
        ),
        "recording_a": r.label_a,
        "recording_b": r.label_b,
        "summary": r.summary.model_dump(),
        "stereo_and_reverb": r.stereo.model_dump() if r.stereo else None,
        "frequency_band_balance": [b.model_dump() for b in r.band_balance],
        "formal_sections": [sec.model_dump() for sec in r.sections],
        "top_divergence_highlights": [h.model_dump() for h in r.highlights],
        "repeat_or_jump_flags": [f.model_dump() for f in r.repeat_flags],
        "key_timeline": [k.model_dump() for k in r.key_timeline],
        "baseline_listening_guide": r.listening_guide,
    }
    body = json.dumps(payload, indent=2)
    return Response(
        content=body,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="comparison-{job_id}-llm.json"',
        },
    )


@app.delete("/api/jobs/{job_id}")
async def delete_job(job_id: str) -> dict[str, str]:
    deleted = job_manager.delete_job(job_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Job not found.")
    return {"status": "deleted", "job_id": job_id}
