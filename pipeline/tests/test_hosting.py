"""What changes when the app runs on a hosting service, behind its proxy."""

import io

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from aa_drums import web
from aa_drums.audio import compress_to_mp3

PROGRESS = "abcdef012345"
PERSON = {"email": "ana@example.com", "password": "uma senha comprida", "name": "Ana"}


def _register(app, **headers):
    return TestClient(app).post("/api/account", json=PERSON, headers=headers)


def test_cookie_is_secure_behind_an_https_proxy(tmp_path):
    app = web.create_app(tmp_path, behind_proxy=True)

    res = _register(app, **{"X-Forwarded-Proto": "https"})

    assert "secure" in res.headers["set-cookie"].lower()


def test_proxy_headers_are_ignored_by_default(tmp_path):
    res = _register(web.create_app(tmp_path), **{"X-Forwarded-Proto": "https"})

    assert "secure" not in res.headers["set-cookie"].lower()


def test_login_limit_counts_each_visitor_behind_the_proxy(tmp_path):
    client = TestClient(web.create_app(tmp_path, behind_proxy=True, invite="certo"))
    wrong = PERSON | {"invite": "errado"}

    for _ in range(50):
        client.post("/api/account", json=wrong, headers={"X-Real-IP": "203.0.113.1"})

    again = client.post("/api/account", json=wrong, headers={"X-Real-IP": "203.0.113.1"})
    other = client.post("/api/account", json=wrong, headers={"X-Real-IP": "203.0.113.2"})
    assert (again.status_code, other.status_code) == (429, 403)


def test_a_lost_connection_can_find_its_sheet(tmp_path):
    client = TestClient(web.create_app(tmp_path))

    made = client.post("/api/demo", headers={"X-Progress-Id": PROGRESS}).json()

    found = client.get(f"/api/progress/{PROGRESS}").json()
    assert found == {"stage": None, "job_id": made["job_id"]}
    assert client.get(made["urls"]["drums_audio"]).headers["content-type"] == "audio/mpeg"
    assert not list((tmp_path / made["job_id"]).glob("*.wav"))


def test_a_lost_connection_can_find_its_error(tmp_path):
    client = TestClient(web.create_app(tmp_path))

    client.post(
        "/api/transcribe",
        files={"file": ("x.mp3", io.BytesIO(b"nada"), "audio/mpeg")},
        headers={"X-Progress-Id": PROGRESS},
    )

    assert client.get(f"/api/progress/{PROGRESS}").json()["error"]


def test_compressed_stem_stays_aligned(tmp_path):
    rate = 44_100
    audio = np.zeros((rate * 3, 2), dtype=np.float32)
    audio[rate : rate + 400] = 0.8
    sf.write(tmp_path / "drums.wav", audio, rate)

    mp3 = compress_to_mp3(tmp_path / "drums.wav")

    decoded, _ = sf.read(mp3)
    onset = int(np.argmax(np.abs(decoded[:, 0]) > 0.3))
    assert abs(onset - rate) < 0.01 * rate
    assert not (tmp_path / "drums.wav").exists()
