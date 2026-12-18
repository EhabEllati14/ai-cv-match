"""Anonymous sessions (spec 05 §1, 04 §4, FR-7).

* The browser holds a random 32-byte token in an HttpOnly cookie; the database stores only its
  SHA-256 hash, so a database leak does not leak usable tokens.
* Expiry slides with activity but never beyond `created_at + session_max_hours` (SES-06).
* The client IP is stored only as HMAC(secret, day + ip) for abuse limits; it rotates daily.
"""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SessionRow

TOKEN_BYTES = 32
LAST_SEEN_WRITE_INTERVAL = timedelta(minutes=1)
CONSENT_VERSION = "consent-2026-12-15"


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def hash_ip(ip: str, secret: str, now: datetime) -> bytes:
    return hmac.new(secret.encode(), f"{now:%Y-%m-%d}|{ip}".encode(), hashlib.sha256).digest()


def _now() -> datetime:
    return datetime.now(UTC)


async def create(
    db: AsyncSession, *, retention: timedelta, ip_hash: bytes | None, now: datetime | None = None
) -> tuple[SessionRow, str]:
    now = now or _now()
    token = new_token()
    row = SessionRow(
        token_hash=hash_token(token),
        ip_hash=ip_hash,
        created_at=now,
        last_seen_at=now,
        expires_at=now + retention,
    )
    db.add(row)
    await db.flush()
    return row, token


async def resolve(
    db: AsyncSession,
    token: str | None,
    *,
    retention: timedelta,
    max_age: timedelta,
    now: datetime | None = None,
) -> SessionRow | None:
    """Return the live session for `token` (extending its expiry), or None."""
    if not token or len(token) > 128:  # noqa: PLR2004 - cheap guard against oversized cookies
        return None
    now = now or _now()
    row = await db.scalar(select(SessionRow).where(SessionRow.token_hash == hash_token(token)))
    if row is None or row.expires_at <= now:
        return None
    hard_limit = row.created_at + max_age
    new_expiry = min(now + retention, hard_limit)
    if new_expiry > row.expires_at or now - row.last_seen_at >= LAST_SEEN_WRITE_INTERVAL:
        await db.execute(
            update(SessionRow)
            .where(SessionRow.id == row.id)
            .values(expires_at=max(new_expiry, row.expires_at), last_seen_at=now)
        )
        row.expires_at = max(new_expiry, row.expires_at)
        row.last_seen_at = now
    return row


async def record_consent(db: AsyncSession, row: SessionRow, now: datetime | None = None) -> None:
    if row.consent_at is None:
        now = now or _now()
        await db.execute(
            update(SessionRow)
            .where(SessionRow.id == row.id)
            .values(consent_at=now, consent_version=CONSENT_VERSION)
        )
        row.consent_at = now
        row.consent_version = CONSENT_VERSION
