import base64
import hashlib
import logging
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from cryptography.fernet import Fernet, MultiFernet
from fastapi import Response

from app.core.config import settings

log = logging.getLogger(__name__)

DEV_SECRET_KEY = "dev-only-change-me"
MIN_SECRET_KEY_LENGTH = 32
_GENERATE_HINT = 'Generate one with: python -c "import secrets;print(secrets.token_urlsafe(48))"'


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode(), hashed.encode())


def create_access_token(user_id: str) -> str:
    exp = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_minutes)
    return jwt.encode({"sub": user_id, "exp": exp}, settings.secret_key, algorithm="HS256")


def decode_access_token(token: str) -> str:
    return jwt.decode(token, settings.secret_key, algorithms=["HS256"])["sub"]


def set_session_cookie(response: Response, user_id: str) -> None:
    """Sign the user in with an HttpOnly session cookie (no Max-Age: it ends with the browser session;
    the JWT inside still expires after access_token_minutes). JavaScript never sees the token."""
    response.set_cookie(
        settings.session_cookie_name, create_access_token(user_id),
        httponly=True, secure=settings.session_cookie_secure, samesite="lax", path="/api",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        settings.session_cookie_name, httponly=True, secure=settings.session_cookie_secure, samesite="lax", path="/api",
    )


def secret_key_problem(key: str | None) -> str | None:
    """Why this SECRET_KEY is unsafe, or None when it is fine."""
    if not key:
        return "SECRET_KEY is empty"
    if key == DEV_SECRET_KEY:
        return "SECRET_KEY is still the development default"
    if len(key) < MIN_SECRET_KEY_LENGTH:
        return f"SECRET_KEY is shorter than {MIN_SECRET_KEY_LENGTH} characters"
    return None


def check_secret_config() -> None:
    """Run at startup. Outside development a weak SECRET_KEY or a malformed ENCRYPTION_KEY stops the app;
    in development a weak SECRET_KEY only logs a warning so local setups keep working."""
    problem = secret_key_problem(settings.secret_key)
    if problem:
        if settings.app_env.strip().lower() == "development":
            log.warning("%s. That is only acceptable for local development (APP_ENV=development). %s",
                        problem, _GENERATE_HINT)
        else:
            raise RuntimeError(f"{problem}, so the app will not start with APP_ENV={settings.app_env}. "
                               f"Set SECRET_KEY in backend/.env. {_GENERATE_HINT}")
    if settings.encryption_key:
        try:
            Fernet(settings.encryption_key.encode())
        except Exception as exc:  # never echo the key itself
            raise RuntimeError("ENCRYPTION_KEY is not a valid Fernet key. Generate one with: "
                               'python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"') from exc


def _legacy_fernet() -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256(settings.secret_key.encode()).digest())
    return Fernet(key)


def _fernet() -> MultiFernet:
    """Encrypts with ENCRYPTION_KEY when set, otherwise with the key derived from SECRET_KEY.
    Values stored under the SECRET_KEY-derived key still decrypt after ENCRYPTION_KEY is added,
    and are re-encrypted with ENCRYPTION_KEY the next time they are saved."""
    keys = [_legacy_fernet()]
    if settings.encryption_key:
        keys.insert(0, Fernet(settings.encryption_key.encode()))
    return MultiFernet(keys)


def encrypt_secret(value: str) -> str:
    """Encrypt provider API keys before storing them. Never return these to the frontend."""
    return _fernet().encrypt(value.encode()).decode()


def decrypt_secret(value: str) -> str:
    return _fernet().decrypt(value.encode()).decode()
