import asyncio
from uuid import uuid4

from argon2.exceptions import VerificationError
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import EmailStr, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .schemas import Schema, utcnow
from .security import COOKIE, PASSWORD, Principal, browser_origin
from .storage import UserRow

router = APIRouter(prefix="/api/v1/auth", tags=["account"])
DUMMY = PASSWORD.hash("invalid-account-placeholder")


class AccountForm(Schema):
    email: EmailStr
    password: SecretStr = Field(min_length=12, max_length=128)


class Confirmation(Schema):
    password: SecretStr = Field(min_length=12, max_length=128)


class AccountView(Schema):
    id: str
    email: str
    csrf_token: str


def view(request: Request, principal: Principal) -> AccountView:
    return AccountView(id=principal.user_id, email=principal.email, csrf_token=request.app.state.auth.proof("csrf", principal.digest))


def account_limits(request: Request, email: str):
    state = request.app.state
    browser_origin(request, state.auth.settings)
    client = request.client.host if request.client else "unknown"
    state.throttle.take("auth-ip", client, 90)
    state.throttle.take("auth-account", state.auth.proof("email", email), 8, 300)


def password_matches(encoded: str, password: SecretStr) -> bool:
    try:
        return PASSWORD.verify(encoded, password.get_secret_value())
    except VerificationError:
        return False


@router.post("/register", status_code=201, response_model=AccountView)
async def register(form: AccountForm, request: Request, response: Response):
    email = str(form.email).casefold()
    account_limits(request, email)
    async with request.app.state.password_slots:
        hashed = await asyncio.to_thread(PASSWORD.hash, form.password.get_secret_value())
    user = UserRow(id=str(uuid4()), email=email, password_hash=hashed, created_at=utcnow())
    try:
        with request.app.state.store.sessions.begin() as session:
            session.add(user)
            session.flush()
            session.expunge(user)
    except IntegrityError:
        raise HTTPException(409, "An account already exists for this email address.") from None
    principal = request.app.state.auth.issue(user, request, response)
    return view(request, principal)


@router.post("/login", response_model=AccountView)
async def login(form: AccountForm, request: Request, response: Response):
    email = str(form.email).casefold()
    account_limits(request, email)
    with request.app.state.store.sessions() as session:
        user = session.scalar(select(UserRow).where(UserRow.email == email))
    async with request.app.state.password_slots:
        accepted = await asyncio.to_thread(password_matches, user.password_hash if user else DUMMY, form.password)
    if not user or not accepted:
        raise HTTPException(401, "The email or password did not match.")
    return view(request, request.app.state.auth.issue(user, request, response))


@router.get("/me", response_model=AccountView)
async def me(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return view(request, request.app.state.auth.authorize(request, allow_legacy=False))


@router.post("/logout")
async def logout(request: Request, response: Response):
    auth = request.app.state.auth
    auth.clear(response, auth.authorize(request, allow_legacy=False))
    return {"status": "signed_out"}


@router.delete("/me")
async def delete_account(form: Confirmation, request: Request, response: Response):
    state = request.app.state
    principal = state.auth.authorize(request, allow_legacy=False)
    state.throttle.take("account-delete", principal.user_id, 4, 300)
    with state.store.sessions() as session:
        user = session.get(UserRow, principal.user_id)
    if not user:
        raise HTTPException(401, "Sign in again.")
    async with state.password_slots:
        accepted = await asyncio.to_thread(password_matches, user.password_hash, form.password)
    if not accepted:
        raise HTTPException(403, "The password did not match.")
    state.deleting_users.add(user.id)
    try:
        tasks = [task for task, owner in state.task_owners.items() if owner == user.id]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        state.private_retrieval.clear_account_cache(user.id)
        with state.store.sessions.begin() as session:
            target = session.get(UserRow, user.id)
            if target is not None:
                session.delete(target)
    finally:
        state.deleting_users.discard(user.id)
    response.delete_cookie(COOKIE, **state.auth.cookie_options())
    return {"status": "account_deleted"}
