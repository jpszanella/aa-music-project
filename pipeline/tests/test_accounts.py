from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from aa_drums.accounts import Accounts
from aa_drums.accounts_api import COOKIE
from aa_drums.cli import app as cli
from aa_drums.web import create_app

PASSWORD = "uma senha comprida"
PROFILE = {"level": "beginner", "styles": ["prog"], "minutes": 20, "days": 3}


def person(app, name: str = "ana") -> TestClient:
    client = TestClient(app)
    body = {"email": f"{name}@example.com", "password": PASSWORD, "name": name}
    assert client.post("/api/account", json=body).status_code == 201
    return client


def test_sign_up_sign_out_and_sign_in(tmp_path: Path) -> None:
    app = create_app(jobs_root=tmp_path)
    client = person(app)
    assert client.get("/api/me").json()["user"]["email"] == "ana@example.com"

    old_cookie = client.cookies[COOKIE]
    client.delete("/api/session")
    assert client.get("/api/me").json()["user"] is None
    client.cookies.set(COOKIE, old_cookie)  # a stolen cookie dies with the session
    assert client.get("/api/songs").status_code == 401

    client = TestClient(app)
    login = {"email": " ANA@example.com ", "password": PASSWORD}
    assert client.post("/api/session", json=login | {"password": "errada"}).status_code == 401
    assert client.post("/api/session", json=login).status_code == 200
    assert client.get("/api/songs").json() == []


def test_session_cookie_is_out_of_reach_of_scripts_and_other_sites(tmp_path: Path) -> None:
    app = create_app(jobs_root=tmp_path)
    body = {"email": "a@example.com", "password": PASSWORD, "name": "a"}
    plain = TestClient(app).post("/api/account", json=body).headers["set-cookie"].lower()
    assert "httponly" in plain and "samesite=lax" in plain and "secure" not in plain
    https = TestClient(app, base_url="https://testserver")
    body["email"] = "b@example.com"
    assert "secure" in https.post("/api/account", json=body).headers["set-cookie"].lower()


def test_database_holds_no_password_nor_session(tmp_path: Path) -> None:
    client = person(create_app(jobs_root=tmp_path))
    db = sqlite3.connect(tmp_path / "accounts.db")
    dump = "\n".join(db.iterdump())
    assert PASSWORD not in dump and client.cookies[COOKIE] not in dump
    if os.name == "posix":
        assert (tmp_path / "accounts.db").stat().st_mode & 0o077 == 0


def test_password_guessing_is_slowed_down(tmp_path: Path) -> None:
    app = create_app(jobs_root=tmp_path)
    person(app)
    client = TestClient(app)
    guess = {"email": "ana@example.com", "password": "errada"}
    codes = [client.post("/api/session", json=guess).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]
    assert client.post("/api/session", json=guess | {"password": PASSWORD}).status_code == 429


@pytest.mark.parametrize(
    "change",
    [{"email": "sem-arroba"}, {"password": "curta"}, {"name": ""}, {"email": "ana@example.com"}],
)
def test_bad_sign_ups_are_refused(tmp_path: Path, change: dict) -> None:
    app = create_app(jobs_root=tmp_path)
    person(app)
    body = {"email": "new@example.com", "password": PASSWORD, "name": "n"} | change
    assert TestClient(app).post("/api/account", json=body).status_code == 422


def test_closed_test_needs_invite_and_login(tmp_path: Path) -> None:
    client = TestClient(create_app(jobs_root=tmp_path, require_login=True, invite="riff"))
    assert client.post("/api/demo").status_code == 401
    body = {"email": "a@example.com", "password": PASSWORD, "name": "a"}
    assert client.post("/api/account", json=body).status_code == 403
    assert client.post("/api/account", json=body | {"invite": "riff"}).status_code == 201
    assert client.post("/api/demo").status_code == 200


def test_library_is_private_and_does_not_expire(tmp_path: Path) -> None:
    app = create_app(jobs_root=tmp_path)
    ana, bia, visitor = person(app), person(app, "bia"), TestClient(app)
    job = ana.post("/api/demo").json()
    guest_job = visitor.post("/api/demo").json()["job_id"]

    assert [song["job_id"] for song in ana.get("/api/songs").json()] == [job["job_id"]]
    for other in (bia, visitor):
        for url in (
            f"/api/jobs/{job['job_id']}",
            job["urls"]["pdf"],
            job["urls"]["original_audio"],
        ):
            assert other.get(url).status_code == 404
        assert other.delete(f"/api/songs/{job['job_id']}").status_code in (401, 404)
        assert other.post(f"/api/songs/{job['job_id']}").status_code in (401, 404)
    assert ana.get(job["urls"]["pdf"]).status_code == 200

    old = time.time() - 48 * 3600
    for name in (job["job_id"], guest_job):
        os.utime(tmp_path / name, (old, old))
    visitor.post("/api/demo")
    assert (tmp_path / job["job_id"]).exists() and not (tmp_path / guest_job).exists()


def test_sheet_made_before_signing_in_can_be_kept(tmp_path: Path) -> None:
    app = create_app(jobs_root=tmp_path)
    job_id = TestClient(app).post("/api/demo").json()["job_id"]
    ana = person(app)
    assert ana.post(f"/api/songs/{job_id}").status_code == 200
    assert TestClient(app).get(f"/api/jobs/{job_id}").status_code == 404


def test_correcting_a_sheet_replaces_it_and_keeps_the_trail(tmp_path: Path) -> None:
    ana = person(create_app(jobs_root=tmp_path))
    ana.put("/api/me/profile", json=PROFILE)
    first = ana.post("/api/demo").json()["job_id"]
    ana.put(f"/api/songs/{first}", json={"trail": True})
    step = ana.get("/api/practice").json()["trails"][0]["steps"][0]
    take = {"trail": step["trail"], "step": step["id"], "bpm": step["bpm"], "result": "clean"}
    assert ana.post("/api/practice", json=take).status_code == 200

    second = ana.post("/api/demo", headers={"X-Replaces-Job": first}).json()["job_id"]
    assert [song["job_id"] for song in ana.get("/api/songs").json()] == [second]
    assert not (tmp_path / first).exists()
    again = ana.get("/api/practice").json()["trails"][0]["steps"][0]
    assert again["trail"] == f"song-{second}" and again["takes"] == 1


def test_nobody_can_replace_the_song_of_someone_else(tmp_path: Path) -> None:
    app = create_app(jobs_root=tmp_path)
    ana, bia = person(app), person(app, "bia")
    job_id = ana.post("/api/demo").json()["job_id"]
    bia.post("/api/demo", headers={"X-Replaces-Job": job_id})
    TestClient(app).post("/api/demo", headers={"X-Replaces-Job": "../../etc"})
    assert ana.get(f"/api/jobs/{job_id}").status_code == 200


def test_deleting_the_account_erases_everything(tmp_path: Path) -> None:
    ana = person(create_app(jobs_root=tmp_path))
    job_id = ana.post("/api/demo").json()["job_id"]
    assert ana.post("/api/me/delete", json={"password": "errada"}).status_code == 403
    assert ana.post("/api/me/delete", json={"password": PASSWORD}).status_code == 200
    assert not (tmp_path / job_id).exists()
    db = sqlite3.connect(tmp_path / "accounts.db")
    for table in ("users", "sessions", "songs", "practice"):
        assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)


def test_reset_password_from_the_server(tmp_path: Path) -> None:
    app = create_app(jobs_root=tmp_path)
    ana = person(app)
    result = CliRunner().invoke(
        cli, ["reset-password", "ana@example.com", "--jobs-dir", str(tmp_path)]
    )
    password = result.output.strip().split(": ")[1]
    assert ana.get("/api/me").json()["user"] is None
    assert Accounts(tmp_path / "accounts.db").check_login("ana@example.com", password)


def test_practice_refuses_unknown_exercises(tmp_path: Path) -> None:
    ana = person(create_app(jobs_root=tmp_path))
    take = {"trail": "pulse", "step": "nada", "bpm": 60, "result": "clean"}
    assert ana.post("/api/practice", json=take).status_code == 404
    assert ana.post("/api/practice", json=take | {"step": "rock-1"}).status_code == 200
    assert sum(ana.get("/api/practice").json()["week"]) == 1
