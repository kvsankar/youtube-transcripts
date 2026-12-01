"""YouTube captions as the raw transcript (TR-4 in docs/specs.md).

Most English videos on YouTube have captions: written by people, or made
by YouTube's own speech recognition. Fetching them takes seconds and no
memory, so the pipeline uses them when they exist and transcribes the
audio only when they do not (or when the user asks for it, TR-5).

Captions are kept as `<video id>.captions.raw.txt`, beside the audio
transcript `<video id>.raw.txt`, so the two never replace each other and
the later steps (`.captions.structured.md`, ...) keep them apart too.
"""

import json
import logging
import tempfile
from pathlib import Path
from typing import Optional

import yt_dlp

from .downloader import JS_RUNTIMES
from .paths import TRANSCRIPTS_DIR


log = logging.getLogger(__name__)

_KIND_NAME = {
    "subtitles": "YouTube captions",
    "automatic": "YouTube automatic captions",
}


def _is_english(lang: str) -> bool:
    return lang == "en" or lang.startswith("en-")


def pick_track(info: dict) -> Optional[tuple[str, str]]:
    """Choose the English captions track, or None when there is none.

    Captions written by people come first. Of YouTube's automatic captions,
    `en-orig` is the speech recognition of an English video; plain `en` is
    taken only when the video itself is in English, because for other
    videos it is a machine translation.
    """
    for lang in info.get("subtitles") or {}:
        if _is_english(lang):
            return "subtitles", lang
    automatic = info.get("automatic_captions") or {}
    if "en-orig" in automatic:
        return "automatic", "en-orig"
    if "en" in automatic and _is_english(info.get("language") or ""):
        return "automatic", "en"
    return None


def json3_text(data: dict) -> str:
    """The text of a YouTube json3 captions file, as one line."""
    words = (
        seg.get("utf8", "")
        for event in data.get("events") or []
        for seg in event.get("segs") or []
    )
    return " ".join("".join(words).split())


def _download_track(url: str, lang: str, kind: str, out_dir: Path) -> Optional[Path]:
    opts = {
        "skip_download": True,
        "writesubtitles": kind == "subtitles",
        "writeautomaticsub": kind == "automatic",
        "subtitleslangs": [lang],
        "subtitlesformat": "json3",
        "outtmpl": str(out_dir / "captions.%(ext)s"),
        "js_runtimes": JS_RUNTIMES,
        "quiet": True,
        "no_warnings": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])
    found = sorted(out_dir.glob("*.json3"))
    return found[0] if found else None


def fetch(url: str, info: dict) -> Optional[tuple[Path, str]]:
    """Save the video's English captions as its raw transcript.

    Returns (path, description of the source), or None when the video has
    no usable English captions.
    """
    track = pick_track(info)
    if track is None:
        return None
    kind, lang = track
    detail = f"{_KIND_NAME[kind]} ({lang})"
    out_path = TRANSCRIPTS_DIR / f"{info['id']}.captions.raw.txt"
    if out_path.exists() and out_path.stat().st_size > 0:
        return out_path, detail

    with tempfile.TemporaryDirectory(prefix="yt-captions-") as tmp:
        path = _download_track(url, lang, kind, Path(tmp))
        if path is None:
            return None
        text = json3_text(json.loads(path.read_text(encoding="utf-8")))
    if not text:
        log.warning("Captions %s of %s are empty", lang, info["id"])
        return None
    out_path.write_text(text, encoding="utf-8")
    return out_path, detail
