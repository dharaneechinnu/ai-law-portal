"""SECRET_KEY checks, the separate ENCRYPTION_KEY, and the failed sign-in limit."""
import logging

import pytest
from cryptography.fernet import Fernet

from app.core import security
from app.core.config import settings
from app.core.rate_limit import FailureLimiter
from conftest import auth

STRONG = "x" * 48


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


# --- limiter -----------------------------------------------------------------------------------------------------

def test_limiter_blocks_after_max_failures_and_frees_after_window():
    clock = FakeClock()
    lim = FailureLimiter(3, 60, clock=clock)
    for _ in range(2):
        lim.record_failure("k")
    assert lim.retry_after("k") == 0
    lim.record_failure("k")
    assert lim.retry_after("k") == 60
    clock.now += 45
    assert lim.retry_after("k") == 15
    clock.now += 15
    assert lim.retry_after("k") == 0


def test_limiter_reset_and_keys_are_separate():
    lim = FailureLimiter(1, 60, clock=FakeClock())
    lim.record_failure("a")
    assert lim.retry_after("a") > 0
    assert lim.retry_after("b") == 0
    lim.reset("a")
    assert lim.retry_after("a") == 0


# --- secret key --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("key, ok", [("", False), (None, False), (security.DEV_SECRET_KEY, False),
                                     ("short-key", False), (STRONG, True)])
def test_secret_key_problem(key, ok):
    assert (security.secret_key_problem(key) is None) is ok


def test_weak_secret_key_refused_outside_development(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "secret_key", security.DEV_SECRET_KEY)
    with pytest.raises(RuntimeError, match="development default"):
        security.check_secret_config()
    monkeypatch.setattr(settings, "secret_key", STRONG)
    security.check_secret_config()


def test_weak_secret_key_only_warns_in_development(monkeypatch, caplog):
    monkeypatch.setattr(settings, "app_env", "development")
    monkeypatch.setattr(settings, "secret_key", security.DEV_SECRET_KEY)
    with caplog.at_level(logging.WARNING):
        security.check_secret_config()
    assert "development default" in caplog.text


def test_malformed_encryption_key_refused(monkeypatch):
    monkeypatch.setattr(settings, "secret_key", STRONG)
    monkeypatch.setattr(settings, "encryption_key", "not-a-fernet-key")
    with pytest.raises(RuntimeError, match="ENCRYPTION_KEY") as e:
        security.check_secret_config()
    assert "not-a-fernet-key" not in str(e.value)


# --- encryption key --------------------------------------------------------------------------------------------

def test_encryption_key_is_used_and_old_values_still_decrypt(monkeypatch):
    monkeypatch.setattr(settings, "encryption_key", None)
    old = security.encrypt_secret("sk-old")

    new_key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "encryption_key", new_key)
    assert security.decrypt_secret(old) == "sk-old"  # stored before ENCRYPTION_KEY was set
    fresh = security.encrypt_secret("sk-new")
    assert Fernet(new_key.encode()).decrypt(fresh.encode()) == b"sk-new"  # new values use ENCRYPTION_KEY

    monkeypatch.setattr(settings, "secret_key", STRONG + "-rotated")
    assert security.decrypt_secret(fresh) == "sk-new"  # rotating SECRET_KEY no longer breaks them


# --- sign-in limit -----------------------------------------------------------------------------------------------

def test_login_paused_after_repeated_failures(client, make_user):
    from app.api import auth as auth_api

    user = make_user("lawyer")
    other = make_user("lawyer")
    try:
        for _ in range(settings.login_max_failures):
            r = client.post("/api/auth/login", json={"email": user["email"], "password": "wrong-password"})
            assert r.status_code == 401

        r = client.post("/api/auth/login", json={"email": user["email"], "password": "Passw0rd!x"})
        assert r.status_code == 429  # even the right password waits until the pause ends
        assert int(r.headers["Retry-After"]) > 0
        assert "Too many failed sign-in attempts" in r.json()["detail"]

        auth(client, other["email"], "Passw0rd!x")  # another account from the same address is unaffected

        auth_api.account_limiter.clear()
        auth(client, user["email"], "Passw0rd!x")
    finally:
        auth_api.account_limiter.clear()
        auth_api.address_limiter.clear()
        client.cookies.clear()


def test_successful_login_clears_failure_count(client, make_user):
    from app.api import auth as auth_api

    user = make_user("lawyer")
    try:
        for _ in range(settings.login_max_failures - 1):
            client.post("/api/auth/login", json={"email": user["email"], "password": "wrong-password"})
        auth(client, user["email"], "Passw0rd!x")
        for _ in range(settings.login_max_failures - 1):
            assert client.post("/api/auth/login", json={"email": user["email"], "password": "nope"}).status_code == 401
    finally:
        auth_api.account_limiter.clear()
        auth_api.address_limiter.clear()
        client.cookies.clear()
