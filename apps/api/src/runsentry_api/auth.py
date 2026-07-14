from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, Header, HTTPException, Request, status
from runsentry_storage.postgres import (
    OrganizationMembership,
    User,
    UserSession,
)
from sqlalchemy import select

password_hasher = PasswordHasher()


@dataclass(frozen=True)
class AuthContext:
    user_id: UUID
    organization_id: UUID
    email: str
    role: str
    csrf_token: str
    session_id: UUID


def hash_token(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_session_values(ttl_seconds: int) -> tuple[str, str, datetime]:
    return (
        secrets.token_urlsafe(32),
        secrets.token_urlsafe(24),
        datetime.now(UTC) + timedelta(seconds=ttl_seconds),
    )


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return password_hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


async def current_auth(request: Request) -> AuthContext:
    cookie_name = request.app.state.dependencies.settings.session_cookie_name
    session_token = request.cookies.get(cookie_name)
    if not session_token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "authentication required")
    dependencies = request.app.state.dependencies
    now = datetime.now(UTC)
    async with dependencies.database.session_factory() as session:
        row = (
            await session.execute(
                select(UserSession, User, OrganizationMembership)
                .join(User, User.id == UserSession.user_id)
                .join(
                    OrganizationMembership,
                    (OrganizationMembership.user_id == User.id)
                    & (OrganizationMembership.organization_id == UserSession.organization_id),
                )
                .where(
                    UserSession.token_hash == hash_token(session_token),
                    UserSession.revoked_at.is_(None),
                    UserSession.expires_at > now,
                    User.is_active.is_(True),
                )
            )
        ).first()
    if row is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "session is invalid or expired")
    stored, user, membership = row
    return AuthContext(
        user_id=user.id,
        organization_id=stored.organization_id,
        email=user.email,
        role=membership.role,
        csrf_token=stored.csrf_token,
        session_id=stored.id,
    )


async def require_csrf(
    auth: Annotated[AuthContext, Depends(current_auth)],
    csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> AuthContext:
    if not csrf_token or not secrets.compare_digest(csrf_token, auth.csrf_token):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "CSRF validation failed")
    return auth
