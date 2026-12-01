"""Tests for JOB-1 to JOB-3 in docs/specs.md (restart recovery and Retry)."""

import pytest

from app import db, jobs


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "jobs.db")
    return jobs.JobStore()


def _restart(_store):
    # A new store on the same database file stands for the restarted process.
    return jobs.JobStore()


def test_job1_running_job_is_requeued(store):
    running = store.create("https://example.com/a")
    store.update(running.id, status="transcribing", progress=40.0)
    waiting = store.create("https://example.com/b")

    failed, requeued = _restart(store).recover_interrupted()

    assert failed == []
    assert [j.id for j in requeued] == [running.id, waiting.id]
    again = store.get(running.id)
    assert again.status == "queued"
    assert again.error is None
    assert again.restarts == 1


def test_job2_second_interruption_fails_with_step_name(store):
    job = store.create("https://example.com/a")
    store.update(job.id, status="transcribing")
    _restart(store).recover_interrupted()
    store.update(job.id, status="transcribing")

    failed, requeued = _restart(store).recover_interrupted()

    assert [j.id for j in failed] == [job.id]
    assert requeued == []
    got = store.get(job.id)
    assert got.status == "failed"
    assert got.error.startswith("Transcription failed: ")
    assert "Retry" in got.error
    assert "submit the URL again" not in got.error


def test_job2_old_failures_are_not_counted(store):
    old = store.create("https://example.com/a")
    store.update(old.id, status="failed", error="Download failed: 403")

    failed, requeued = _restart(store).recover_interrupted()

    assert failed == [] and requeued == []
    assert store.get(old.id).error == "Download failed: 403"


def test_job2_resubmitting_resets_the_allowance(store, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, pipeline

    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(pipeline, "submit", lambda job: None)
    job = store.create("https://example.com/a")
    store.update(job.id, status="failed", error="Transcription failed: x", restarts=1)

    # No `with`: the lifespan (worker start, recovery) is not under test here.
    r = TestClient(main.app).post("/api/jobs", json={"urls": ["https://example.com/a"]})

    assert r.status_code == 200
    got = store.get(job.id)
    assert got.status == "queued"
    assert got.restarts == 0


@pytest.fixture
def client(store, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, pipeline

    submitted: list[str] = []
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(pipeline, "submit", lambda job: submitted.append(job.id))
    # No `with`: the lifespan (worker start, recovery) is not under test here.
    c = TestClient(main.app)
    c.submitted = submitted
    return c


def _failed_job(store):
    job = store.create("https://example.com/a", tags=["talks"])
    store.update(
        job.id,
        status="failed",
        stage_label="Failed",
        title="A webinar",
        audio_path="/data/audio/a.m4a",
        error="Transcription failed: the service stopped",
        restarts=1,
    )
    return store.get(job.id)


def test_job3_retry_queues_a_failed_job_and_keeps_its_details(store, client):
    before = _failed_job(store)

    r = client.post(f"/api/jobs/{before.id}/retry")

    assert r.status_code == 200
    got = store.get(before.id)
    assert r.json()["id"] == got.id
    assert got.status == "queued"
    assert got.error is None
    assert got.progress == 0.0
    assert got.restarts == 0
    assert got.title == "A webinar"
    assert got.tags == ["talks"]
    assert got.created_at == before.created_at
    assert got.audio_path == "/data/audio/a.m4a"
    assert client.submitted == [before.id]


def test_job3_second_retry_is_refused_and_not_queued_twice(store, client):
    job = _failed_job(store)

    first = client.post(f"/api/jobs/{job.id}/retry")
    second = client.post(f"/api/jobs/{job.id}/retry")

    assert first.status_code == 200
    assert second.status_code == 409
    assert client.submitted == [job.id]


@pytest.mark.parametrize("status", ["queued", "downloading", "transcribing", "done"])
def test_job3_retry_refuses_a_job_that_did_not_fail(store, client, status):
    job = store.create("https://example.com/a")
    store.update(job.id, status=status, progress=40.0)

    r = client.post(f"/api/jobs/{job.id}/retry")

    assert r.status_code == 409
    got = store.get(job.id)
    assert got.status == status and got.progress == 40.0
    assert client.submitted == []


def test_job3_retry_of_an_unknown_job_is_not_found(client):
    r = client.post("/api/jobs/no-such-job/retry")

    assert r.status_code == 404
    assert client.submitted == []


# --- TR-5: transcribe the audio even when YouTube has captions --------------

def test_tr5_new_job_can_ask_for_the_audio(store, client):
    r = client.post(
        "/api/jobs",
        json={"urls": ["https://example.com/new"], "transcribe_audio": True},
    )

    assert r.status_code == 200
    job = store.get(r.json()["jobs"][0]["id"])
    assert job.transcribe_audio is True


def test_tr5_new_job_uses_captions_by_default(store, client):
    r = client.post("/api/jobs", json={"urls": ["https://example.com/new"]})

    assert store.get(r.json()["jobs"][0]["id"]).transcribe_audio is False


def _captions_job(store, status="done"):
    job = store.create("https://example.com/a", tags=["talks"])
    store.update(
        job.id,
        status=status,
        title="A webinar",
        audio_path=None,
        raw_transcript_path="/t/a.captions.raw.txt",
        structured_transcript_path="/t/a.captions.structured.md",
        summary_path="/t/a.captions.summary.md",
        transcript_source="captions",
        transcript_detail="YouTube automatic captions (en-orig)",
    )
    return store.get(job.id)


@pytest.mark.parametrize("status", ["done", "failed"])
def test_tr5_transcribe_audio_requeues_a_captions_job(store, client, status):
    before = _captions_job(store, status)

    r = client.post(f"/api/jobs/{before.id}/transcribe-audio")

    assert r.status_code == 200
    got = store.get(before.id)
    assert got.status == "queued"
    assert got.transcribe_audio is True
    assert got.raw_transcript_path is None
    assert got.structured_transcript_path is None
    assert got.summary_path is None
    assert got.transcript_source is None
    assert got.title == "A webinar" and got.tags == ["talks"]
    assert got.created_at == before.created_at
    assert client.submitted == [before.id]


def test_tr5_transcribe_audio_twice_queues_once(store, client):
    job = _captions_job(store)

    first = client.post(f"/api/jobs/{job.id}/transcribe-audio")
    second = client.post(f"/api/jobs/{job.id}/transcribe-audio")

    assert (first.status_code, second.status_code) == (200, 409)
    assert client.submitted == [job.id]


def test_tr5_transcribe_audio_refuses_a_running_job(store, client):
    job = _captions_job(store, status="structuring")

    r = client.post(f"/api/jobs/{job.id}/transcribe-audio")

    assert r.status_code == 409
    assert store.get(job.id).status == "structuring"
    assert client.submitted == []


def test_tr5_transcribe_audio_refuses_a_job_already_from_the_audio(store, client):
    job = _captions_job(store)
    store.update(job.id, transcript_source="audio")

    assert client.post(f"/api/jobs/{job.id}/transcribe-audio").status_code == 409


def test_tr5_transcribe_audio_of_an_unknown_job_is_not_found(client):
    assert client.post("/api/jobs/nope/transcribe-audio").status_code == 404


def test_tr6_old_transcripts_are_recorded_as_from_the_audio(tmp_path, monkeypatch):
    import sqlite3

    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE jobs (id TEXT PRIMARY KEY, url TEXT NOT NULL, status TEXT NOT NULL, "
        "progress REAL NOT NULL DEFAULT 0, stage_label TEXT NOT NULL DEFAULT 'Queued', "
        "title TEXT, audio_path TEXT, raw_transcript_path TEXT, "
        "structured_transcript_path TEXT, error TEXT, created_at REAL NOT NULL, "
        "updated_at REAL NOT NULL)"
    )
    conn.execute(
        "INSERT INTO jobs VALUES ('old', 'https://e/a', 'done', 100, 'Done', 'T', "
        "'/a.m4a', '/a.raw.txt', '/a.structured.md', NULL, 1, 1)"
    )
    conn.execute(
        "INSERT INTO jobs VALUES ('new', 'https://e/b', 'failed', 0, 'Failed', NULL, "
        "NULL, NULL, NULL, 'Download failed: x', 1, 1)"
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(db, "DB_PATH", path)

    s = jobs.JobStore()

    old = s.get("old")
    assert old.transcript_source == "audio"
    assert old.transcript_detail == "faster-whisper medium"
    assert old.transcribe_audio is False
    assert s.get("new").transcript_source is None
