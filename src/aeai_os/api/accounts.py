from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr

from aeai_os.api.auth import AdminUser
from aeai_os.security.sessions import COOKIE, MAX_AGE, AccountError, Accounts


class Credentials(BaseModel):
    username: str = Field(pattern=r"^[a-zA-Z0-9_.@-]{3,80}$")
    password: SecretStr = Field(min_length=12, max_length=256)


class Signup(Credentials):
    invitation: SecretStr = Field(min_length=32, max_length=100)


def account_router(accounts: Accounts) -> APIRouter:
    router = APIRouter(prefix="/auth", tags=["auth"])

    def throttle(request: Request):
        try:
            accounts.limit(request.client.host if request.client else "local")
        except AccountError as exc:
            raise HTTPException(429, str(exc)) from None

    def sign_in(request: Request, body: Credentials, response: Response):
        try:
            token = accounts.login(
                body.username.lower(),
                body.password.get_secret_value(),
                request.cookies.get(COOKIE, ""),
            )
        except AccountError as exc:
            raise HTTPException(401, str(exc)) from None
        response.set_cookie(
            COOKIE,
            token,
            max_age=MAX_AGE,
            httponly=True,
            secure=request.url.scheme == "https",
            samesite="strict",
            path="/",
        )
        return {"signed_in": True}

    @router.post("/login")
    def login(request: Request, body: Credentials, response: Response):
        throttle(request)
        return sign_in(request, body, response)

    @router.post("/register", status_code=201)
    def register(request: Request, body: Signup, response: Response):
        throttle(request)
        try:
            accounts.register(
                body.username.lower(),
                body.password.get_secret_value(),
                body.invitation.get_secret_value().strip(),
            )
        except AccountError as exc:
            raise HTTPException(400, str(exc)) from None
        return sign_in(request, body, response)

    @router.post("/logout")
    def logout(request: Request, response: Response):
        accounts.logout(request.cookies.get(COOKIE, ""))
        response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict")
        return {"signed_in": False}

    @router.post("/invitations", status_code=201)
    def invite(actor: AdminUser):
        return {"invitation": accounts.invite()}

    return router
