"""Auth stub: signup, token, /me, and every way a token can be wrong."""

import uuid

import jwt
import pytest

from recall_radar.config import Settings, get_settings
from recall_radar.core.security import create_access_token

PASSWORD = "correct horse battery"


def signup(client, email="ada@example.com", password=PASSWORD, **extra):
    return client.post("/api/v1/auth/signup", json={"email": email, "password": password, **extra})


def login(client, email="ada@example.com", password=PASSWORD):
    # OAuth2 password form: `username` carries the email, sent form-encoded.
    return client.post("/api/v1/auth/token", data={"username": email, "password": password})


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_signup_returns_a_working_token(client):
    resp = signup(client, display_name="Ada")
    assert resp.status_code == 201
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 7 * 24 * 3600

    me = client.get("/api/v1/auth/me", headers=auth(body["access_token"]))
    assert me.status_code == 200
    assert me.json()["email"] == "ada@example.com"
    assert me.json()["display_name"] == "Ada"
    assert "password_hash" not in me.json()


def test_password_is_hashed_not_stored(client, db):
    from recall_radar.models import User

    signup(client)
    stored = db.query(User).one().password_hash
    assert stored != PASSWORD
    assert stored.startswith("$argon2")


def test_login_with_correct_password(client):
    signup(client)
    resp = login(client)
    assert resp.status_code == 200
    me = client.get("/api/v1/auth/me", headers=auth(resp.json()["access_token"]))
    assert me.json()["email"] == "ada@example.com"


def test_email_is_case_insensitive(client):
    signup(client, email="Ada@Example.com")
    assert login(client, email="ADA@example.COM").status_code == 200
    dup = signup(client, email="ada@example.com")
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "email_taken"


@pytest.mark.parametrize(
    ("email", "password"),
    [
        ("ada@example.com", "wrong password"),
        ("nobody@example.com", PASSWORD),  # same answer, so nobody can probe which emails exist
    ],
)
def test_bad_login_is_rejected(client, email, password):
    signup(client)
    resp = login(client, email=email, password=password)
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_credentials"
    assert resp.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "not-an-email", "password": PASSWORD},
        {"email": "ada@example.com", "password": "short"},
    ],
)
def test_signup_validation(client, payload):
    resp = client.post("/api/v1/auth/signup", json=payload)
    assert resp.status_code == 422
    # The submitted values (incl. passwords) are never echoed back.
    assert "input" not in resp.json()["error"]["details"][0]


def test_me_requires_a_token(client):
    resp = client.get("/api/v1/auth/me")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "not_authenticated"
    assert resp.headers["WWW-Authenticate"] == "Bearer"


def test_rejects_bad_tokens(client):
    token = signup(client).json()["access_token"]
    user_id = jwt.decode(token, options={"verify_signature": False})["sub"]
    expired, _ = create_access_token(uuid.UUID(user_id), minutes=-1)
    forged = jwt.encode({"sub": user_id, "exp": 9999999999}, "someone-elses-secret-" * 3, "HS256")
    unknown_user, _ = create_access_token(uuid.uuid4())

    for bad in ["garbage", token[:-4] + "abcd", expired, forged, unknown_user]:
        resp = client.get("/api/v1/auth/me", headers=auth(bad))
        assert resp.status_code == 401, bad
        assert resp.json()["error"]["code"] == "not_authenticated"


def test_public_routes_stay_public(client):
    assert client.get("/api/v1/recalls").status_code == 200
    assert client.get("/healthz").status_code == 200


def test_production_refuses_default_jwt_secret(monkeypatch):
    monkeypatch.setenv("ENV", "production")
    monkeypatch.delenv("JWT_SECRET", raising=False)
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(_env_file=None)
    monkeypatch.setenv("JWT_SECRET", "x" * 48)
    assert Settings(_env_file=None).env == "production"
    get_settings.cache_clear()


def test_empty_jwt_secret_falls_back_in_dev_but_not_production(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "")
    monkeypatch.setenv("ENV", "development")
    assert len(Settings(_env_file=None).jwt_secret) >= 32
    monkeypatch.setenv("ENV", "production")
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(_env_file=None)
    get_settings.cache_clear()
