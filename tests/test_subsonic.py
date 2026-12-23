import json
from pathlib import Path

import httpx

from app.subsonic import SubsonicClient


def _make_mock_transport(songs: list[dict], use_search3: bool = True) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/rest/ping"):
            return httpx.Response(200, json={"subsonic-response": {"status": "ok", "version": "1.16.1"}})
        if path.endswith("/rest/search3"):
            if use_search3:
                offset = int(request.url.params.get("songOffset", "0"))
                count = int(request.url.params.get("songCount", "500"))
                return httpx.Response(
                    200,
                    json={
                        "subsonic-response": {
                            "status": "ok",
                            "searchResult3": {"song": songs[offset : offset + count]},
                        }
                    },
                )
            return httpx.Response(200, json={"subsonic-response": {"status": "ok", "searchResult3": {}}})
        if path.endswith("/rest/getAlbumList2"):
            return httpx.Response(
                200,
                json={
                    "subsonic-response": {
                        "status": "ok",
                        "albumList2": {"album": [{"id": "alb-1", "name": "Album 1"}]},
                    }
                },
            )
        if path.endswith("/rest/getAlbum"):
            return httpx.Response(
                200,
                json={"subsonic-response": {"status": "ok", "album": {"id": "alb-1", "song": songs}}},
            )
        if path.endswith("/rest/download") or path.endswith("/rest/stream"):
            return httpx.Response(
                200,
                content=b"FAKE_AUDIO_BYTES",
                headers={"content-type": "audio/mpeg"},
            )
        return httpx.Response(404, text="not found")

    return httpx.MockTransport(handler)


def _sample_songs() -> list[dict]:
    return [
        {
            "id": "t1",
            "title": "Symphony No. 5 in C-sharp minor: IV. Adagietto (Sehr langsam)",
            "artist": "Leonard Bernstein / New York Philharmonic",
            "album": "Mahler: Symphony No. 5",
            "year": 1963,
            "duration": 598,
            "suffix": "flac",
            "bitRate": 750,
        },
        {
            "id": "t2",
            "title": "Symphony No. 5: IV. Adagietto - Sehr langsam",
            "artist": "Herbert von Karajan / Berliner Philharmoniker",
            "album": "Mahler: Symphonie Nr. 5",
            "year": 1973,
            "duration": 715,
            "suffix": "mp3",
            "bitRate": 320,
        },
        {
            "id": "t3",
            "title": "Goldberg Variations, BWV 988: Aria",
            "artist": "Glenn Gould",
            "album": "Bach: Goldberg Variations (1981)",
            "year": 1981,
            "duration": 185,
            "suffix": "m4a",
            "bitRate": 256,
        },
    ]


def test_subsonic_sync_cache_search_and_matches(tmp_path: Path) -> None:
    cache_file = tmp_path / "subsonic_cache.json"
    client = SubsonicClient(
        url="http://subsonic.example.local:4747/",
        username="tester",
        password="secret",
        cache_path=cache_file,
        transport=_make_mock_transport(_sample_songs(), use_search3=True),
    )

    assert client.ping() == "1.16.1"
    count, synced_at = client.sync_library()
    assert count == 3
    assert synced_at > 0
    assert cache_file.exists()

    # Reload into a new client instance to verify local cache persistence
    reloaded = SubsonicClient(
        url="http://subsonic.example.local:4747/",
        username="tester",
        password="secret",
        cache_path=cache_file,
        transport=_make_mock_transport([], use_search3=True),
    )
    assert reloaded.cached_count == 3

    # Multi-token search hits both Mahler Adagietto recordings
    results, total = reloaded.search_tracks("mahler adagietto")
    assert total == 2
    assert {t.id for t in results} == {"t1", "t2"}

    # Matching versions for t1 should rank t2 first and exclude Gould
    matches = reloaded.find_matching_versions("t1")
    assert len(matches) >= 1
    assert matches[0].id == "t2"
    assert all(m.id != "t3" for m in matches)


def test_subsonic_fallback_to_albums_and_download(tmp_path: Path) -> None:
    cache_file = tmp_path / "subsonic_cache.json"
    client = SubsonicClient(
        url="http://subsonic.example.local:4747/",
        username="tester",
        password="secret",
        cache_path=cache_file,
        transport=_make_mock_transport(_sample_songs(), use_search3=False),
    )

    count, _ = client.sync_library()
    assert count == 3

    dest = client.download_track("t1", tmp_path / "job", "file_a")
    assert dest.exists()
    assert dest.suffix == ".flac"
    assert dest.read_bytes() == b"FAKE_AUDIO_BYTES"

    # Verify cache JSON structure
    raw = json.loads(cache_file.read_text(encoding="utf-8"))
    assert raw["track_count"] == 3
    assert len(raw["tracks"]) == 3


def test_build_stream_url(tmp_path: Path) -> None:
    client = SubsonicClient(
        url="http://subsonic.example.local:4747/",
        username="tester",
        password="secret",
        cache_path=tmp_path / "cache.json",
    )
    url, params = client.build_stream_url("t1")
    assert url == "http://subsonic.example.local:4747/rest/stream"
    assert params["id"] == "t1"
    assert params["u"] == "tester"
    assert "t" in params and "s" in params
