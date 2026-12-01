"""Tests for TR-4 in docs/specs.md (YouTube captions as the transcript)."""

import json

from app import captions


def _info(subtitles=None, automatic=None, language="en"):
    return {
        "id": "vid123",
        "language": language,
        "subtitles": subtitles or {},
        "automatic_captions": automatic or {},
    }


def test_tr4_prefers_captions_written_by_people():
    info = _info(subtitles={"en-GB": [{}]}, automatic={"en-orig": [{}], "en": [{}]})

    assert captions.pick_track(info) == ("subtitles", "en-GB")


def test_tr4_takes_youtubes_automatic_english_captions():
    info = _info(automatic={"de": [{}], "en-orig": [{}], "en": [{}]})

    assert captions.pick_track(info) == ("automatic", "en-orig")


def test_tr4_takes_automatic_en_when_the_video_is_in_english():
    assert captions.pick_track(_info(automatic={"en": [{}]})) == ("automatic", "en")


def test_tr4_ignores_captions_translated_from_another_language():
    # A Hindi video lists automatic "en" captions, translated by YouTube.
    info = _info(automatic={"hi-orig": [{}], "en": [{}]}, language="hi")

    assert captions.pick_track(info) is None


def test_tr4_ignores_live_chat_and_finds_nothing_without_english():
    info = _info(subtitles={"live_chat": [{}]}, automatic={"fr-orig": [{}]}, language="fr")

    assert captions.pick_track(info) is None


def test_tr4_json3_text_joins_the_words_in_order():
    data = {
        "events": [
            {"tStartMs": 0, "segs": [{"utf8": "so"}, {"utf8": " today"}, {"utf8": " we"}]},
            {"tStartMs": 900, "aAppend": 1, "segs": [{"utf8": "\n"}]},
            {"tStartMs": 1000, "segs": [{"utf8": "talk about"}, {"utf8": "  the corona"}]},
            {"tStartMs": 2000},
        ]
    }

    assert captions.json3_text(data) == "so today we talk about the corona"


def test_tr4_fetch_writes_a_captions_transcript(tmp_path, monkeypatch):
    calls = []

    def fake_download(url, lang, kind, out_dir):
        calls.append((lang, kind))
        path = out_dir / "vid123.json3"
        path.write_text(json.dumps({"events": [{"segs": [{"utf8": "hello there"}]}]}))
        return path

    monkeypatch.setattr(captions, "TRANSCRIPTS_DIR", tmp_path)
    monkeypatch.setattr(captions, "_download_track", fake_download)

    got = captions.fetch("https://youtu.be/vid123", _info(automatic={"en-orig": [{}]}))

    assert got is not None
    path, detail = got
    assert path == tmp_path / "vid123.captions.raw.txt"
    assert path.read_text(encoding="utf-8") == "hello there"
    assert detail == "YouTube automatic captions (en-orig)"
    assert calls == [("en-orig", "automatic")]


def test_tr4_fetch_reuses_a_saved_captions_transcript(tmp_path, monkeypatch):
    (tmp_path / "vid123.captions.raw.txt").write_text("saved", encoding="utf-8")
    monkeypatch.setattr(captions, "TRANSCRIPTS_DIR", tmp_path)
    monkeypatch.setattr(captions, "_download_track", lambda *a: (_ for _ in ()).throw(AssertionError))

    path, _ = captions.fetch("https://youtu.be/vid123", _info(automatic={"en-orig": [{}]}))

    assert path.read_text(encoding="utf-8") == "saved"


def test_tr4_fetch_returns_none_for_empty_captions(tmp_path, monkeypatch):
    def fake_download(url, lang, kind, out_dir):
        path = out_dir / "vid123.json3"
        path.write_text(json.dumps({"events": [{"segs": [{"utf8": "\n"}]}]}))
        return path

    monkeypatch.setattr(captions, "TRANSCRIPTS_DIR", tmp_path)
    monkeypatch.setattr(captions, "_download_track", fake_download)

    assert captions.fetch("https://youtu.be/vid123", _info(automatic={"en-orig": [{}]})) is None
    assert not (tmp_path / "vid123.captions.raw.txt").exists()
