"""Tests for the mark-job-irrelevant feature."""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_session
from app.main import app
from app import models  # noqa: F401 — registers tables
from app.models import Job, JobStatus
from app.repository import JobRepository


@pytest.fixture
def session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")

    @event.listens_for(engine, "connect")
    def _pragma(dbapi_conn, _):
        c = dbapi_conn.cursor()
        c.execute("PRAGMA journal_mode=WAL")
        c.close()

    Base.metadata.create_all(engine)
    Sess = sessionmaker(bind=engine)
    s = Sess()
    yield s
    s.close()


@pytest.fixture
def client(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'route.db'}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    Sess = sessionmaker(bind=engine)

    def _override():
        s = Sess()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_session] = _override
    with TestClient(app) as c:
        c._Sess = Sess  # expose for assertions
        yield c
    app.dependency_overrides.clear()


def _mk(repo, h, **kw):
    return repo.add_job(title="Eng", company="Acme", source="linkedin", job_hash=h, **kw)


# --- Column migration ------------------------------------------------------

def test_columns_exist(session):
    cols = {c["name"] for c in inspect(session.get_bind()).get_columns("jobs")}
    assert {"is_irrelevant", "marked_irrelevant_at"} <= cols


# --- Repository filtering -------------------------------------------------

def test_irrelevant_hidden_by_default_shown_when_included(session):
    repo = JobRepository(session)
    keep = _mk(repo, "keep")
    hide = _mk(repo, "hide")
    repo.set_job_irrelevant(hide.id, True)

    default_ids = {j.id for j in repo.list_jobs()}
    assert keep.id in default_ids
    assert hide.id not in default_ids
    assert repo.count_jobs_filtered() == 1

    incl_ids = {j.id for j in repo.list_jobs(include_irrelevant=True)}
    assert {keep.id, hide.id} <= incl_ids
    assert repo.count_jobs_filtered(include_irrelevant=True) == 2


def test_irrelevant_excluded_from_dashboard_counts(session):
    repo = JobRepository(session)
    _mk(repo, "hi", fit_score=95)
    _mk(repo, "lo")  # unscored
    hide = _mk(repo, "hide", fit_score=99)
    repo.set_job_irrelevant(hide.id, True)

    assert repo.count_active_jobs() == 2
    assert repo.count_high_match_jobs(min_score=90) == 1
    assert repo.count_unscored_jobs() == 1
    assert repo.count_new_since(datetime(2000, 1, 1)) == 2


# --- Route round-trip ---------------------------------------------------

def test_route_roundtrips_and_stamps_timestamp(client):
    repo = JobRepository(client._Sess())
    job = _mk(repo, "r1")
    jid = job.id

    r = client.post(f"/api/jobs/{jid}/irrelevant", json={"is_irrelevant": True})
    assert r.status_code == 200
    assert r.json()["is_irrelevant"] is True

    s = client._Sess()
    assert s.get(Job, jid).marked_irrelevant_at is not None
    s.close()

    r = client.post(f"/api/jobs/{jid}/irrelevant", json={"is_irrelevant": False})
    assert r.status_code == 200
    assert r.json()["is_irrelevant"] is False

    s = client._Sess()
    assert s.get(Job, jid).marked_irrelevant_at is None
    s.close()


def test_route_missing_and_invalid_ids(client):
    assert client.post("/api/jobs/999999/irrelevant", json={"is_irrelevant": True}).status_code == 404
    assert client.post("/api/jobs/0/irrelevant", json={"is_irrelevant": True}).status_code == 422
    assert client.post("/api/jobs/-3/irrelevant", json={"is_irrelevant": True}).status_code == 422


# --- Regression: no validator coupling --------------------------------

def test_marking_irrelevant_leaves_status_active_rejected_untouched(session):
    repo = JobRepository(session)
    job = _mk(repo, "reg", status=JobStatus.SAVED)
    repo.set_job_irrelevant(job.id, True)

    session.refresh(job)
    assert job.status == JobStatus.SAVED
    assert job.is_active is True
    assert job.is_rejected is False
