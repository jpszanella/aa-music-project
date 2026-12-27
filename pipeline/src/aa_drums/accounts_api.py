"""Routes for signing in, the profile, the song library and practice."""

import datetime as dt
import hmac
import json
import shutil
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from aa_drums import trails
from aa_drums.accounts import MAX_SONGS, MIN_PASSWORD, SESSION_SEC, AccountError, Accounts

COOKIE = "aa_session"
_WINDOW_SEC = 15 * 60
_MAX_FAILURES = {"email": 10, "address": 50}


class Credentials(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class NewAccount(Credentials):
    name: str = Field(min_length=1, max_length=60)
    invite: str = Field(default="", max_length=100)


class Profile(BaseModel):
    level: Literal[trails.LEVELS]
    styles: list[Literal[trails.STYLES]] = Field(max_length=len(trails.STYLES))
    minutes: int = Field(ge=5, le=180)
    days: int = Field(ge=1, le=7)


class Password(BaseModel):
    password: str = Field(max_length=200)


class Take(BaseModel):
    trail: str = Field(max_length=40)
    step: str = Field(max_length=40)
    bpm: int = Field(ge=20, le=400)
    result: Literal[trails.RESULTS]


class TrailSwitch(BaseModel):
    trail: bool


class FailureLimit:
    """Slows down password guessing, per e-mail and per address. Kept in memory."""

    def __init__(self) -> None:
        self.failures: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def check(self, keys: list[tuple[str, str]]) -> None:
        since = time.time() - _WINDOW_SEC
        for key in keys:
            recent = self.failures.get(key)
            while recent and recent[0] < since:
                recent.popleft()
            if recent and len(recent) >= _MAX_FAILURES[key[0]]:
                raise HTTPException(429, "Muitas tentativas. Espere 15 minutos e tente de novo.")

    def add(self, keys: list[tuple[str, str]]) -> None:
        if len(self.failures) > 10_000:
            self.failures.clear()
        for key in keys:
            self.failures[key].append(time.time())


class AccountRoutes:
    def __init__(
        self, accounts: Accounts, jobs_root: Path, require_login: bool, invite: str | None
    ) -> None:
        self.accounts, self.jobs_root = accounts, jobs_root
        self.require_login, self.invite = require_login, invite
        self.limit = FailureLimit()
        self.router = APIRouter()
        self._add_routes()

    def visitor(self, request: Request) -> dict[str, Any] | None:
        """The signed-in person, if any."""
        token = request.cookies.get(COOKIE)
        return self.accounts.session_user(token) if token else None

    def member(self, request: Request) -> dict[str, Any]:
        user = self.visitor(request)
        if not user:
            raise HTTPException(401, "Entre na sua conta para continuar.")
        return user

    def may_transcribe(self, request: Request) -> dict[str, Any] | None:
        user = self.member(request) if self.require_login else self.visitor(request)
        if user:
            songs = {song["job_id"] for song in self.accounts.songs(user["id"])}
            if len(songs - {request.headers.get("x-replaces-job")}) >= MAX_SONGS:
                raise HTTPException(
                    409, f"Sua conta guarda até {MAX_SONGS} músicas. Apague uma em Praticar."
                )
        return user

    def may_open(self, request: Request, job_id: str) -> None:
        """Sheets in a library are private; the others open for whoever has the address."""
        owner = self.accounts.owner(job_id)
        if owner is not None:
            user = self.visitor(request)
            if not user or user["id"] != owner:
                raise HTTPException(404, "Transcrição não encontrada.")

    def keep(self, user: dict[str, Any] | None, request: Request, job_id: str, title: str) -> None:
        """Put a new sheet in the library, in the place of the one it corrects."""
        if not user:
            return
        self.accounts.add_song(user["id"], job_id, title)
        old = request.headers.get("x-replaces-job", "")
        if old and old != job_id and self.accounts.owner(old) == user["id"]:
            self.accounts.replace_song(user["id"], old, job_id)
            shutil.rmtree(self.jobs_root / old, ignore_errors=True)

    def _sign_in(self, request: Request, response: Response, user_id: int) -> None:
        response.set_cookie(
            COOKIE,
            self.accounts.open_session(user_id),
            max_age=SESSION_SEC,
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
        )

    def _read_job(self, job_id: str) -> tuple[dict, list]:
        folder = self.jobs_root / job_id
        sync_map = json.loads((folder / "sync_map.json").read_text(encoding="utf-8"))
        rhythm = folder / "rhythm.json"
        return sync_map, json.loads(rhythm.read_text(encoding="utf-8")) if rhythm.exists() else []

    def _song_trails(self, user_id: int) -> list[trails.Trail]:
        found = []
        for song in self.accounts.songs(user_id):
            if song["trail"]:
                sync_map, rhythm = self._read_job(song["job_id"])
                trail = trails.song_trail(song["job_id"], song["title"], sync_map, rhythm)
                if trail.steps:
                    found.append(trail)
        return found

    def _plan(self, user: dict[str, Any]) -> dict[str, Any]:
        log = self.accounts.practice(user["id"])
        now = time.time()
        # Days are counted in Brazilian time, where the people testing are.
        zone = dt.timezone(dt.timedelta(hours=-3))
        today = dt.datetime.now(zone).date()
        monday = today - dt.timedelta(days=today.weekday())
        days = {dt.datetime.fromtimestamp(take["at"], zone).date() for take in log}
        week = [(monday + dt.timedelta(days=i)) in days for i in range(7)]
        return trails.plan(user["profile"], self._song_trails(user["id"]), log, now) | {
            "week": week,
            "goal": user["profile"].get("days", 3),
        }

    def _add_routes(self) -> None:
        accounts, router = self.accounts, self.router
        Member = Annotated[dict[str, Any], Depends(self.member)]  # noqa: N806

        def public(user: dict[str, Any] | None) -> dict[str, Any]:
            return {
                "user": user and {key: user[key] for key in ("email", "name", "profile")},
                "require_login": self.require_login,
                "invite_needed": bool(self.invite),
                "min_password": MIN_PASSWORD,
            }

        @router.get("/api/me")
        def me(request: Request) -> dict[str, Any]:
            return public(self.visitor(request))

        @router.post("/api/account", status_code=201)
        def register(body: NewAccount, request: Request, response: Response) -> dict[str, Any]:
            address = [("address", request.client.host if request.client else "")]
            self.limit.check(address)
            if self.invite and not hmac.compare_digest(
                body.invite.strip().encode(), self.invite.encode()
            ):
                self.limit.add(address)
                raise HTTPException(403, "O código de convite não confere.")
            try:
                user_id = accounts.register(body.email, body.password, body.name)
            except AccountError as exc:
                raise HTTPException(422, str(exc)) from exc
            self._sign_in(request, response, user_id)
            return {"ok": True}

        @router.post("/api/session")
        def sign_in(body: Credentials, request: Request, response: Response) -> dict[str, Any]:
            keys = [
                ("email", body.email.strip().lower()),
                ("address", request.client.host if request.client else ""),
            ]
            self.limit.check(keys)
            user_id = accounts.check_login(body.email, body.password)
            if user_id is None:
                self.limit.add(keys)
                raise HTTPException(401, "E-mail ou senha não conferem.")
            self._sign_in(request, response, user_id)
            return {"ok": True}

        @router.delete("/api/session")
        def sign_out(request: Request, response: Response) -> dict[str, Any]:
            accounts.close_session(request.cookies.get(COOKIE, ""))
            response.delete_cookie(COOKIE)
            return {"ok": True}

        @router.put("/api/me/profile")
        def set_profile(body: Profile, user: Member) -> dict[str, Any]:
            accounts.set_profile(user["id"], body.model_dump())
            return {"ok": True}

        @router.post("/api/me/delete")
        def delete_account(body: Password, user: Member, response: Response) -> dict[str, Any]:
            keys = [("email", user["email"])]
            self.limit.check(keys)
            if accounts.check_login(user["email"], body.password) != user["id"]:
                self.limit.add(keys)
                raise HTTPException(403, "A senha não confere.")
            for job_id in accounts.delete_user(user["id"]):
                shutil.rmtree(self.jobs_root / job_id, ignore_errors=True)
            response.delete_cookie(COOKIE)
            return {"ok": True}

        @router.get("/api/songs")
        def songs(user: Member) -> list[dict[str, Any]]:
            return accounts.songs(user["id"])

        def own_song(job_id: str, user: Member) -> str:
            if accounts.owner(job_id) != user["id"]:
                raise HTTPException(404, "Música não encontrada.")
            return job_id

        Song = Annotated[str, Depends(own_song)]  # noqa: N806

        @router.put("/api/songs/{job_id}")
        def change_song(job_id: Song, body: TrailSwitch) -> dict[str, Any]:
            if body.trail:
                sync_map, rhythm = self._read_job(job_id)
                if not trails.song_trail(job_id, "", sync_map, rhythm).steps:
                    raise HTTPException(
                        422, "Essa partitura tem poucas notas para montar uma trilha."
                    )
            accounts.set_song_trail(job_id, body.trail)
            return {"ok": True}

        @router.delete("/api/songs/{job_id}")
        def delete_song(job_id: Song, user: Member) -> dict[str, Any]:
            accounts.delete_song(user["id"], job_id)
            shutil.rmtree(self.jobs_root / job_id, ignore_errors=True)
            return {"ok": True}

        @router.get("/api/practice")
        def practice(user: Member) -> dict[str, Any]:
            return self._plan(user)

        @router.post("/api/practice")
        def add_take(body: Take, user: Member) -> dict[str, Any]:
            known = {
                (trail.id, step.id)
                for trail in [*self._song_trails(user["id"]), *trails.TRAILS]
                for step in trail.steps
            }
            if (body.trail, body.step) not in known:
                raise HTTPException(404, "Exercício não encontrado.")
            accounts.log_practice(user["id"], body.trail, body.step, body.bpm, body.result)
            return self._plan(user)
