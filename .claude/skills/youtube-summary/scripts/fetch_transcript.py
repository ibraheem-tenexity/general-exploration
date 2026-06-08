#!/usr/bin/env python3
"""Fetch a YouTube video's metadata and transcript.

Usage:
    python3 fetch_transcript.py <youtube_url_or_id> [--lang en] [--json]

Strategy (most reliable first):
  1. youtube-transcript-api, if installed and youtube.com is reachable.
  2. InnerTube fallback (works when only *.googleapis.com is reachable):
       - /player (IOS client)  -> metadata + caption tracks
       - /next   (WEB client)  -> the video's own getTranscript params
       - /get_transcript       -> transcript text

Always prints metadata (title, author, duration, description + chapters).
If the transcript cannot be retrieved, it says so explicitly and still
returns the metadata/chapters, which are usually enough to summarize.

Designed to depend only on the Python standard library; it will *use*
youtube-transcript-api if it happens to be installed, but never requires it.
"""

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

# Public InnerTube key (the WEB client key shipped in YouTube's ytcfg).
INNERTUBE_KEY = "AIzaSyB-63vPrdThhKuerbB2N_l7Kwwcxj6yUAc"
INNERTUBE_BASE = "https://youtubei.googleapis.com/youtubei/v1"

IOS_CLIENT = {
    "clientName": "IOS",
    "clientVersion": "20.10.4",
    "deviceModel": "iPhone16,2",
    "hl": "en",
}
IOS_UA = "com.google.ios.youtube/20.10.4 (iPhone16,2; U; CPU iOS 18_3_2 like Mac OS X;)"
WEB_CLIENT = {"clientName": "WEB", "clientVersion": "2.20240726.00.00", "hl": "en"}


def extract_video_id(s: str) -> str:
    """Accept a raw 11-char id or any common YouTube URL form."""
    s = s.strip()
    if re.fullmatch(r"[0-9A-Za-z_-]{11}", s):
        return s
    patterns = [
        r"(?:youtu\.be/)([0-9A-Za-z_-]{11})",
        r"(?:v=)([0-9A-Za-z_-]{11})",
        r"(?:/shorts/)([0-9A-Za-z_-]{11})",
        r"(?:/embed/)([0-9A-Za-z_-]{11})",
        r"(?:/live/)([0-9A-Za-z_-]{11})",
    ]
    for p in patterns:
        m = re.search(p, s)
        if m:
            return m.group(1)
    raise ValueError(f"Could not extract a video id from: {s!r}")


def _post(endpoint: str, body: dict, ua: str, key: bool = True) -> dict:
    url = f"{INNERTUBE_BASE}/{endpoint}?prettyPrint=false"
    if key:
        url += f"&key={INNERTUBE_KEY}"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": ua},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def _deep_find(obj, key):
    """Yield every value stored under `key` anywhere in a nested structure."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == key:
                yield v
            else:
                yield from _deep_find(v, key)
    elif isinstance(obj, list):
        for v in obj:
            yield from _deep_find(v, key)


def get_metadata(video_id: str) -> dict:
    """Title, author, duration, view count, and description via /player (IOS)."""
    body = {
        "context": {"client": IOS_CLIENT},
        "videoId": video_id,
        "contentCheckOk": True,
        "racyCheckOk": True,
    }
    data = _post("player", body, IOS_UA)
    vd = data.get("videoDetails", {})
    visitor = data.get("responseContext", {}).get("visitorData", "")
    caps = (
        data.get("captions", {})
        .get("playerCaptionsTracklistRenderer", {})
        .get("captionTracks", [])
    )
    return {
        "video_id": video_id,
        "title": vd.get("title"),
        "author": vd.get("author"),
        "length_seconds": int(vd.get("lengthSeconds", 0) or 0),
        "view_count": vd.get("viewCount"),
        "description": vd.get("shortDescription", ""),
        "caption_langs": [c.get("languageCode") for c in caps],
        "has_captions": bool(caps),
        "visitor_data": visitor,
    }


def parse_chapters(description: str) -> list:
    """Pull `MM:SS Title` / `HH:MM:SS Title` chapter lines out of a description."""
    chapters = []
    for line in description.splitlines():
        m = re.search(r"((?:\d{1,2}:)?\d{1,2}:\d{2})\s*[-–—]?\s*(.+)", line.strip())
        if m and m.group(2).strip():
            chapters.append({"time": m.group(1), "title": m.group(2).strip()})
    return chapters


# ---- Transcript: method 1 (library) ---------------------------------------

def transcript_via_library(video_id: str, lang: str):
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError:
        return None
    try:
        api = YouTubeTranscriptApi()
        fetched = api.fetch(video_id, languages=[lang, "en"])
        return " ".join(s.text for s in fetched).strip() or None
    except Exception:
        return None


# ---- Transcript: method 2 (InnerTube) -------------------------------------

def _get_transcript_params(video_id: str, visitor: str):
    """Ask /next for the video's own getTranscript params (correctly encoded)."""
    body = {
        "context": {"client": dict(WEB_CLIENT, visitorData=visitor)},
        "videoId": video_id,
    }
    try:
        data = _post("next", body, "Mozilla/5.0")
    except urllib.error.HTTPError:
        return None
    blob = json.dumps(data)
    m = re.search(r'getTranscriptEndpoint"\s*:\s*\{\s*"params"\s*:\s*"([^"]+)"', blob)
    return m.group(1) if m else None


def transcript_via_innertube(video_id: str, visitor: str):
    params = _get_transcript_params(video_id, visitor)
    if not params:
        return None
    body = {
        "context": {"client": dict(WEB_CLIENT, visitorData=visitor)},
        "params": params,
    }
    try:
        data = _post("get_transcript", body, "Mozilla/5.0")
    except urllib.error.HTTPError:
        return None
    segs = list(_deep_find(data, "transcriptSegmentRenderer"))
    lines = []
    for s in segs:
        runs = s.get("snippet", {}).get("runs", [])
        txt = "".join(r.get("text", "") for r in runs).strip()
        if txt:
            lines.append(txt)
    return " ".join(lines).strip() or None


def fetch(video_id: str, lang: str) -> dict:
    meta = {}
    try:
        meta = get_metadata(video_id)
    except Exception as e:
        meta = {"video_id": video_id, "metadata_error": f"{type(e).__name__}: {e}"}

    transcript = transcript_via_library(video_id, lang)
    method = "youtube-transcript-api" if transcript else None
    if not transcript:
        transcript = transcript_via_innertube(video_id, meta.get("visitor_data", ""))
        if transcript:
            method = "innertube"

    meta.pop("visitor_data", None)
    meta["chapters"] = parse_chapters(meta.get("description", ""))
    meta["transcript"] = transcript
    meta["transcript_method"] = method
    meta["transcript_available"] = bool(transcript)
    return meta


def main():
    ap = argparse.ArgumentParser(description="Fetch YouTube metadata + transcript")
    ap.add_argument("video", help="YouTube URL or 11-char video id")
    ap.add_argument("--lang", default="en", help="Preferred transcript language")
    ap.add_argument("--json", action="store_true", help="Emit raw JSON")
    args = ap.parse_args()

    vid = extract_video_id(args.video)
    result = fetch(vid, args.lang)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    def hms(sec):
        h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

    print(f"TITLE: {result.get('title')}")
    print(f"AUTHOR: {result.get('author')}")
    if result.get("length_seconds"):
        print(f"DURATION: {hms(result['length_seconds'])}")
    if result.get("view_count"):
        print(f"VIEWS: {result['view_count']}")
    print(f"URL: https://youtu.be/{vid}")
    if result.get("chapters"):
        print("\nCHAPTERS:")
        for c in result["chapters"]:
            print(f"  {c['time']}  {c['title']}")
    print("\nDESCRIPTION:")
    print(result.get("description", "").strip())
    print("\n" + "=" * 70)
    if result["transcript_available"]:
        print(f"TRANSCRIPT (via {result['transcript_method']}):\n")
        print(result["transcript"])
    else:
        print("TRANSCRIPT: NOT AVAILABLE.")
        print(
            "Could not retrieve the transcript (no captions, or the network/"
            "endpoint is restricted). Summarize from the title, chapters, and "
            "description above, and state that the summary is based on metadata."
        )


if __name__ == "__main__":
    main()
