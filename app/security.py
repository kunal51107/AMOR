import base64
import binascii
import hashlib
import hmac
import os
import secrets
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException, Request, Response
from sqlalchemy import delete, select

from .config import Settings, secret
from .network import ServiceError
from .schemas import utcnow
from .storage import AuthSessionRow, CredentialRow, Store, UserRow, aware

COOKIE = "amor_session"
MUTATIONS = {"POST", "PUT", "PATCH", "DELETE"}
PASSWORD = PasswordHasher()


class BodyLimit:
    def __init__(self, app, limit: int):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in MUTATIONS:
            await self.app(scope, receive, send)
            return
        body = bytearray()
        while True:
            chunk = await receive()
            if chunk["type"] == "http.disconnect":
                return
            remaining = self.limit - len(body)
            if len(chunk.get("body", b"")) > remaining:
                from starlette.responses import JSONResponse
                await JSONResponse({"detail": "Request body is too large."}, 413)(scope, receive, send)
                return
            body.extend(chunk.get("body", b""))
            if not chunk.get("more_body"):
                break

        pending = {"type": "http.request", "body": bytes(body), "more_body": False}

        async def buffered():
            nonlocal pending
            if pending is not None:
                result, pending = pending, None
                return result
            return await receive()

        await self.app(scope, buffered, send)


class Throttle:
    def __init__(self):
        self.entries: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()

    def take(self, scope: str, identity: str, allowed: int, window: int = 60):
        key = scope, identity
        now = time.monotonic()
        events = self.entries.setdefault(key, deque())
        while events and now - events[0] >= window:
            events.popleft()
        if len(events) >= allowed:
            retry = max(1, int(window - now + events[0]) + 1)
            raise HTTPException(429, "Too many requests. Try again shortly.", headers={"Retry-After": str(retry)})
        events.append(now)
        self.entries.move_to_end(key)
        if len(self.entries) > 10000:
            self.entries.popitem(last=False)


def browser_origin(request: Request, settings: Settings) -> None:
    origin = request.headers.get("origin")
    if origin is not None and origin not in settings.origins:
        raise HTTPException(403, "This request origin is not permitted.")


@dataclass(frozen=True)
class Principal:
    user_id: str | None
    email: str | None = None
    digest: str | None = None


class Sessions:
    def __init__(self, store: Store, settings: Settings):
        configured = secret(settings.session_secret_key)
        self.key = configured.encode() if configured else os.urandom(32)
        self.store, self.settings = store, settings

    def proof(self, purpose: str, value: str) -> str:
        return hmac.new(self.key, f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()

    def identify(self, token: str | None) -> Principal | None:
        if not token or len(token) != 43:
            return None
        digest = self.proof("session", token)
        with self.store.sessions() as session:
            row = session.get(AuthSessionRow, digest)
            if row is None or aware(row.expires_at) <= utcnow():
                return None
            user = session.get(UserRow, row.user_id)
            return Principal(user.id, user.email, digest) if user else None

    def issue(self, user: UserRow, request: Request, response: Response) -> Principal:
        token = secrets.token_urlsafe(32)
        digest = self.proof("session", token)
        expires = utcnow() + timedelta(seconds=self.settings.session_ttl)
        old = self.identify(request.cookies.get(COOKIE))
        with self.store.sessions.begin() as session:
            session.execute(delete(AuthSessionRow).where(AuthSessionRow.expires_at <= utcnow()))
            if old and old.digest:
                session.execute(delete(AuthSessionRow).where(AuthSessionRow.digest == old.digest))
            session.add(AuthSessionRow(digest=digest, user_id=user.id, expires_at=expires))
        response.set_cookie(COOKIE, token, max_age=self.settings.session_ttl, **self.cookie_options())
        return Principal(user.id, user.email, digest)

    def cookie_options(self) -> dict:
        production = self.settings.environment == "production"
        return {"httponly": True, "secure": production, "path": "/",
                "samesite": "none" if production and self.settings.cross_site_cookies else "lax"}

    def clear(self, response: Response, principal: Principal) -> None:
        with self.store.sessions.begin() as session:
            session.execute(delete(AuthSessionRow).where(AuthSessionRow.digest == principal.digest))
        response.delete_cookie(COOKIE, **self.cookie_options())

    def authorize(self, request: Request, *, allow_legacy: bool = True) -> Principal:
        principal = self.identify(request.cookies.get(COOKIE))
        if principal is None:
            if self.settings.legacy_local and allow_legacy:
                return Principal(None)
            raise HTTPException(401, "Sign in to access your research workspace.")
        if request.method in MUTATIONS:
            browser_origin(request, self.settings)
            provided = request.headers.get("x-csrf-token", "")
            if not hmac.compare_digest(provided.encode(), self.proof("csrf", principal.digest).encode()):
                raise HTTPException(403, "The session verification token is invalid. Reload and try again.")
        return principal


class Vault:
    def __init__(self, store: Store, configured: str):
        self.store = store
        self.cipher = None
        if configured:
            try:
                key = base64.b64decode(configured, altchars=b"-_", validate=True)
                if len(key) != 32:
                    raise ValueError()
                self.cipher = AESGCM(key)
            except (ValueError, binascii.Error):
                raise ValueError("CREDENTIAL_ENCRYPTION_KEY must encode exactly 32 random bytes") from None

    def require_key(self):
        if self.cipher is None:
            raise HTTPException(503, "Credential storage is unavailable. Configure the backend encryption key.")
        return self.cipher

    @staticmethod
    def aad(user_id: str, kind: str, identifier: str, provider: str, version: int) -> bytes:
        return f"amor:{version}:{user_id}:{kind}:{identifier}:{provider}".encode()

    def get(self, user_id: str, kind: str) -> CredentialRow | None:
        with self.store.sessions() as session:
            return session.get(CredentialRow, (user_id, kind))

    def resolve(self, user_id: str, kind: str, identifier: str) -> str:
        row = self.get(user_id, kind)
        if row is None or row.id != identifier:
            raise ServiceError("credentials", "credential_disconnected")
        if row.version != 1 or self.cipher is None:
            raise ServiceError(row.provider, "credential_unavailable")
        try:
            return self.cipher.decrypt(
                row.nonce, row.ciphertext, self.aad(user_id, kind, row.id, row.provider, row.version),
            ).decode()
        except (InvalidTag, UnicodeError):
            raise ServiceError(row.provider, "credential_unavailable") from None

    def save(self, user_id: str, kind: str, provider: str, model: str | None, raw: str, previous: str | None):
        cipher = self.require_key()
        identifier, nonce = str(uuid4()), os.urandom(12)
        ciphertext = cipher.encrypt(nonce, raw.encode(), self.aad(user_id, kind, identifier, provider, 1))
        with self.store.sessions.begin() as session:
            session.execute(select(UserRow.id).where(UserRow.id == user_id).with_for_update())
            row = session.get(CredentialRow, (user_id, kind))
            if (row.id if row else None) != previous:
                raise HTTPException(409, "The connection changed during testing. Reload and try again.")
            session.merge(CredentialRow(
                user_id=user_id, kind=kind, id=identifier, provider=provider, model=model,
                ciphertext=ciphertext, nonce=nonce, version=1, status="connected", tested_at=utcnow(),
            ))
        return self.get(user_id, kind)

    def mark(self, user_id: str, kind: str, identifier: str, status: str):
        with self.store.sessions.begin() as session:
            row = session.get(CredentialRow, (user_id, kind), with_for_update=True)
            if row and row.id == identifier:
                row.status, row.tested_at = status, utcnow()

    def remove(self, user_id: str, kind: str):
        with self.store.sessions.begin() as session:
            session.execute(select(UserRow.id).where(UserRow.id == user_id).with_for_update())
            session.execute(delete(CredentialRow).where(CredentialRow.user_id == user_id, CredentialRow.kind == kind))
