"""Tests for TR-4 and TR-5 in docs/specs.md (where the transcript comes from)."""

import asyncio
from pathlib import Path

import pytest

from app import captions, db, downloader, jobs, pipeline, structurer, summarizer, transcriber


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "jobs.db")
    s = jobs.JobStore()
    monkeypatch.setattr(pipeline, "store", s)
    return s


@pytest.fixture
def fakes(tmp_path, monkeypatch):
    calls: list[str] = []
    has_captions = {"value": True}

    def probe(url):
        calls.append("probe")
        return {"id": "vid123", "title": "A webinar"}

    def fetch(url, info):
        calls.append("captions")
        if not has_captions["value"]:
            return None
        path = tmp_path / "vid123.captions.raw.txt"
        path.write_text("from captions")
        return path, "YouTube automatic captions (en-orig)"

    def download_audio(url, on_progress, info=None):
        calls.append("audio")
        return tmp_path / "vid123.m4a", "A webinar"

    def transcribe(audio_path, on_progress):
        calls.append("whisper")
        path = tmp_path / "vid123.raw.txt"
        path.write_text("from audio")
        return path

    async def structure(raw_path, on_progress=None):
        calls.append(f"structure:{Path(raw_path).name}")
        return tmp_path / "s.md"

    async def summarize(structured_path, on_progress=None):
        return tmp_path / "sum.md"

    monkeypatch.setattr(downloader, "probe", probe)
    monkeypatch.setattr(downloader, "download_audio", download_audio)
    monkeypatch.setattr(captions, "fetch", fetch)
    monkeypatch.setattr(transcriber, "transcribe", transcribe)
    monkeypatch.setattr(transcriber, "describe", lambda: "whisper.cpp, ggml-test.bin")
    monkeypatch.setattr(structurer, "structure_transcript", structure)
    monkeypatch.setattr(summarizer, "summarize_transcript", summarize)
    return calls, has_captions


def _run(job_id):
    asyncio.run(pipeline._run_one(job_id))


def test_tr4_uses_captions_and_skips_the_audio(store, fakes):
    calls, _ = fakes
    job = store.create("https://youtu.be/vid123")

    _run(job.id)

    got = store.get(job.id)
    assert got.status == "done"
    assert "audio" not in calls and "whisper" not in calls
    assert "structure:vid123.captions.raw.txt" in calls
    assert got.transcript_source == "captions"
    assert got.transcript_detail == "YouTube automatic captions (en-orig)"
    assert got.title == "A webinar"


def test_tr4_without_captions_transcribes_the_audio(store, fakes):
    calls, has_captions = fakes
    has_captions["value"] = False
    job = store.create("https://youtu.be/vid123")

    _run(job.id)

    got = store.get(job.id)
    assert got.status == "done"
    assert calls[:4] == ["probe", "captions", "audio", "whisper"]
    assert got.transcript_source == "audio"
    assert got.transcript_detail == "whisper.cpp, ggml-test.bin"


def test_tr4_a_captions_error_falls_back_to_the_audio(store, fakes, monkeypatch):
    calls, _ = fakes

    def broken(url, info):
        raise RuntimeError("HTTP 429")

    monkeypatch.setattr(captions, "fetch", broken)
    job = store.create("https://youtu.be/vid123")

    _run(job.id)

    got = store.get(job.id)
    assert got.status == "done"
    assert got.transcript_source == "audio"


def test_tr5_override_transcribes_the_audio_even_with_captions(store, fakes):
    calls, _ = fakes
    job = store.create("https://youtu.be/vid123", transcribe_audio=True)

    _run(job.id)

    got = store.get(job.id)
    assert "captions" not in calls
    assert "whisper" in calls
    assert "structure:vid123.raw.txt" in calls
    assert got.transcript_source == "audio"
    assert got.transcribe_audio is True
