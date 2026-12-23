import hashlib
import json
import re
import secrets
import threading
import time
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Optional

import httpx

from app.config import (
    SUBSONIC_API_VERSION,
    SUBSONIC_CACHE_PATH,
    SUBSONIC_CLIENT,
    SUBSONIC_PASSWORD,
    SUBSONIC_URL,
    SUBSONIC_USER,
)
from app.schemas import SubsonicTrack


class SubsonicError(RuntimeError):
    """Raised when a Subsonic API request fails or returns an error envelope."""


def _normalize_text(text: str) -> str:
    """Lowercase and strip punctuation/extra whitespace for fuzzy track matching."""
    cleaned = text.lower()
    cleaned = re.sub(r"[\(\)\[\]\{\}:;,._\-/]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _song_to_track(raw: dict[str, Any]) -> SubsonicTrack:
    return SubsonicTrack(
        id=str(raw["id"]),
        title=str(raw.get("title") or "Untitled"),
        artist=str(raw.get("artist") or raw.get("albumArtist") or ""),
        album=str(raw.get("album") or ""),
        year=raw.get("year") if isinstance(raw.get("year"), int) else None,
        duration=raw.get("duration") if isinstance(raw.get("duration"), int) else None,
        suffix=str(raw.get("suffix") or "").lower(),
        bitRate=raw.get("bitRate") if isinstance(raw.get("bitRate"), int) else None,
        size=raw.get("size") if isinstance(raw.get("size"), int) else None,
        contentType=str(raw.get("contentType") or ""),
        track=raw.get("track") if isinstance(raw.get("track"), int) else None,
        discNumber=raw.get("discNumber") if isinstance(raw.get("discNumber"), int) else None,
    )


def format_track_label(track: SubsonicTrack) -> str:
    """Build a concise human-readable label for a track."""
    parts = []
    if track.artist:
        parts.append(track.artist)
    parts.append(track.title)
    label = " – ".join(parts)
    if track.year:
        label = f"{label} ({track.year})"
    return label


class SubsonicClient:
    """Thread-safe Subsonic REST API client with local JSON track list caching."""

    def __init__(
        self,
        url: str = SUBSONIC_URL,
        username: str = SUBSONIC_USER,
        password: str = SUBSONIC_PASSWORD,
        cache_path: Path = SUBSONIC_CACHE_PATH,
        api_version: str = SUBSONIC_API_VERSION,
        client_name: str = SUBSONIC_CLIENT,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self.url = url.rstrip("/")
        self.username = username
        self.password = password
        self.cache_path = cache_path
        self.api_version = api_version
        self.client_name = client_name
        self._transport = transport

        self._tracks: list[SubsonicTrack] = []
        self._tracks_by_id: dict[str, SubsonicTrack] = {}
        self._synced_at: Optional[float] = None
        self._load_cache()

    @property
    def configured(self) -> bool:
        return bool(self.url and self.username and self.password)

    @property
    def cached_count(self) -> int:
        with self._lock:
            return len(self._tracks)

    @property
    def synced_at(self) -> Optional[float]:
        with self._lock:
            return self._synced_at

    def configure(self, url: str, username: str, password: str) -> None:
        with self._lock:
            self.url = url.rstrip("/")
            self.username = username.strip()
            self.password = password

    def _auth_params(self) -> dict[str, str]:
        if not self.configured:
            raise SubsonicError(
                "Subsonic credentials are not configured. Set URL, username, and password."
            )
        salt = secrets.token_hex(6)
        token = hashlib.md5(f"{self.password}{salt}".encode("utf-8")).hexdigest()
        return {
            "u": self.username,
            "t": token,
            "s": salt,
            "v": self.api_version,
            "c": self.client_name,
            "f": "json",
        }

    def _make_client(self, timeout: float = 30.0) -> httpx.Client:
        return httpx.Client(timeout=timeout, transport=self._transport, follow_redirects=True)

    def _request_json(self, endpoint: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        query = self._auth_params()
        if params:
            query.update(params)
        endpoint_path = endpoint.lstrip("/")
        full_url = f"{self.url}/rest/{endpoint_path}"

        try:
            with self._make_client(timeout=30.0) as client:
                resp = client.get(full_url, params=query)
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise SubsonicError(f"Failed to reach Subsonic server at {self.url}: {exc}") from exc

        try:
            payload = resp.json()
        except ValueError as exc:
            raise SubsonicError(
                f"Subsonic returned non-JSON response from {endpoint_path}."
            ) from exc

        envelope = payload.get("subsonic-response")
        if not isinstance(envelope, dict):
            raise SubsonicError(f"Unexpected Subsonic response format from {endpoint_path}.")

        if envelope.get("status") != "ok":
            err = envelope.get("error") or {}
            msg = err.get("message") or "Unknown Subsonic API error"
            code = err.get("code")
            raise SubsonicError(f"Subsonic error ({code}): {msg}" if code is not None else msg)

        return envelope

    def ping(self) -> Optional[str]:
        """Verify connectivity and authentication. Returns server API version."""
        env = self._request_json("ping")
        return env.get("version")

    def _load_cache(self) -> None:
        if not self.cache_path.exists():
            return
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            raw_tracks = data.get("tracks", [])
            tracks = [SubsonicTrack.model_validate(t) for t in raw_tracks]
            with self._lock:
                self._tracks = tracks
                self._tracks_by_id = {t.id: t for t in tracks}
                self._synced_at = data.get("synced_at")
        except Exception:
            # Ignore corrupt cache; user can re-sync
            return

    def _save_cache(self, tracks: list[SubsonicTrack], synced_at: float) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "server_url": self.url,
            "synced_at": synced_at,
            "track_count": len(tracks),
            "tracks": [t.model_dump(exclude={"score"}) for t in tracks],
        }
        tmp_path = self.cache_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload), encoding="utf-8")
        tmp_path.replace(self.cache_path)

    def _fetch_all_via_search3(self) -> list[SubsonicTrack]:
        tracks: list[SubsonicTrack] = []
        seen: set[str] = set()
        page_size = 500
        offset = 0

        while True:
            env = self._request_json(
                "search3",
                {
                    "query": "",
                    "artistCount": 0,
                    "albumCount": 0,
                    "songCount": page_size,
                    "songOffset": offset,
                },
            )
            result = env.get("searchResult3") or {}
            songs = result.get("song") or []
            if not songs:
                break
            for raw in songs:
                t = _song_to_track(raw)
                if t.id not in seen:
                    seen.add(t.id)
                    tracks.append(t)
            if len(songs) < page_size:
                break
            offset += len(songs)

        return tracks

    def _fetch_all_via_albums(self) -> list[SubsonicTrack]:
        tracks: list[SubsonicTrack] = []
        seen: set[str] = set()
        page_size = 500
        offset = 0

        while True:
            env = self._request_json(
                "getAlbumList2",
                {
                    "type": "alphabeticalByName",
                    "size": page_size,
                    "offset": offset,
                },
            )
            album_list = (env.get("albumList2") or {}).get("album") or []
            if not album_list:
                break
            for alb in album_list:
                alb_id = alb.get("id")
                if not alb_id:
                    continue
                alb_env = self._request_json("getAlbum", {"id": alb_id})
                songs = (alb_env.get("album") or {}).get("song") or []
                for raw in songs:
                    t = _song_to_track(raw)
                    if t.id not in seen:
                        seen.add(t.id)
                        tracks.append(t)
            if len(album_list) < page_size:
                break
            offset += len(album_list)

        return tracks

    def sync_library(self) -> tuple[int, float]:
        """Fetch all tracks from Subsonic and persist them to local JSON cache."""
        tracks = self._fetch_all_via_search3()
        if not tracks:
            tracks = self._fetch_all_via_albums()

        synced_at = time.time()
        self._save_cache(tracks, synced_at)
        with self._lock:
            self._tracks = tracks
            self._tracks_by_id = {t.id: t for t in tracks}
            self._synced_at = synced_at
        return len(tracks), synced_at

    def get_track(self, track_id: str) -> Optional[SubsonicTrack]:
        with self._lock:
            return self._tracks_by_id.get(str(track_id))

    def search_tracks(self, query: str = "", limit: int = 100) -> tuple[list[SubsonicTrack], int]:
        """Search locally cached tracks using case-insensitive multi-token matching."""
        q_norm = _normalize_text(query)
        tokens = [tok for tok in q_norm.split(" ") if tok]

        with self._lock:
            snapshot = list(self._tracks)

        if not tokens:
            total = len(snapshot)
            return snapshot[:limit], total

        scored: list[tuple[float, SubsonicTrack]] = []
        for t in snapshot:
            title_norm = _normalize_text(t.title)
            haystack = _normalize_text(f"{t.title} {t.artist} {t.album} {t.year or ''}")
            if not all(tok in haystack for tok in tokens):
                continue

            # Prefer matches where tokens appear in the track title
            title_hits = sum(1 for tok in tokens if tok in title_norm)
            score = title_hits * 2.0
            if q_norm in title_norm:
                score += 3.0
            scored.append((score, t.model_copy(update={"score": round(score, 2)})))

        scored.sort(key=lambda item: (-item[0], item[1].title.lower(), item[1].artist.lower()))
        results = [item[1] for item in scored[:limit]]
        return results, len(scored)

    def find_matching_versions(self, track_id: str, limit: int = 50) -> list[SubsonicTrack]:
        """Find candidate alternate recordings of the same track from the local cache."""
        with self._lock:
            target = self._tracks_by_id.get(str(track_id))
            if target is None:
                return []
            snapshot = list(self._tracks)

        target_title = _normalize_text(target.title)
        target_tokens = set(t for t in target_title.split(" ") if len(t) > 1)
        target_dur = target.duration

        candidates: list[tuple[float, SubsonicTrack]] = []
        for t in snapshot:
            if t.id == target.id:
                continue
            cand_title = _normalize_text(t.title)
            if not cand_title:
                continue

            seq_ratio = SequenceMatcher(None, target_title, cand_title).ratio()
            cand_tokens = set(tok for tok in cand_title.split(" ") if len(tok) > 1)
            if target_tokens and cand_tokens:
                jaccard = len(target_tokens & cand_tokens) / len(target_tokens | cand_tokens)
            else:
                jaccard = 0.0

            score = 0.65 * seq_ratio + 0.35 * jaccard
            # Slight boost for similar durations (common for different performances of same movement)
            if target_dur and t.duration and target_dur > 0:
                dur_diff = abs(t.duration - target_dur) / max(target_dur, t.duration)
                if dur_diff < 0.25:
                    score += 0.1 * (1.0 - dur_diff / 0.25)

            if score >= 0.42:
                candidates.append((score, t.model_copy(update={"score": round(score, 3)})))

        candidates.sort(key=lambda item: (-item[0], item[1].artist.lower(), item[1].album.lower()))
        return [item[1] for item in candidates[:limit]]

    def build_stream_url(self, track_id: str) -> tuple[str, dict[str, str]]:
        """Build the authenticated Subsonic /rest/stream URL and query parameters."""
        params = self._auth_params()
        params["id"] = str(track_id)
        return f"{self.url}/rest/stream", params

    def download_track(self, track_id: str, dest_dir: Path, stem: str) -> Path:
        """Download a track from Subsonic into `dest_dir/{stem}.{ext}`."""
        track = self.get_track(track_id)
        ext = f".{track.suffix}" if track and track.suffix else ".mp3"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"{stem}{ext}"

        params = self._auth_params()
        params["id"] = str(track_id)

        last_err: Exception | None = None
        for endpoint in ("download", "stream"):
            full_url = f"{self.url}/rest/{endpoint}"
            try:
                with self._make_client(timeout=180.0) as client:
                    with client.stream("GET", full_url, params=params) as resp:
                        resp.raise_for_status()
                        ctype = resp.headers.get("content-type", "").lower()
                        if "application/json" in ctype or "text/xml" in ctype:
                            body = resp.read().decode("utf-8", errors="replace")
                            raise SubsonicError(
                                f"Subsonic {endpoint} returned an error payload: {body[:300]}"
                            )
                        written = 0
                        with dest.open("wb") as out:
                            for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                                if chunk:
                                    out.write(chunk)
                                    written += len(chunk)
                        if written == 0:
                            raise SubsonicError(f"Downloaded empty file for track {track_id}.")
                        return dest
            except Exception as exc:
                last_err = exc
                dest.unlink(missing_ok=True)

        raise SubsonicError(f"Failed to download track '{track_id}' from Subsonic: {last_err}")
