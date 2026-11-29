"""JWT 签发与校验、Argon2id 密码哈希。"""

import uuid
from datetime import UTC, datetime, timedelta

import jwt
from pwdlib import PasswordHash

from app.core.exceptions import UnauthorizedError

_password_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    return _password_hasher.verify(password, hashed)


def create_access_token(user_id: uuid.UUID, secret_key: str, expires_minutes: int) -> str:
    now = datetime.now(UTC)
    payload: dict[str, object] = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=expires_minutes),
    }
    return jwt.encode(payload, secret_key, algorithm="HS256")


def decode_access_token(token: str, secret_key: str) -> uuid.UUID:
    try:
        payload = jwt.decode(token, secret_key, algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Token 无效或已过期") from exc
    sub = payload.get("sub")
    try:
        return uuid.UUID(str(sub))
    except ValueError as exc:
        raise UnauthorizedError("Token 载荷无效") from exc
