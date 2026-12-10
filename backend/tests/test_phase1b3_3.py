import os
import uuid
import hmac
import hashlib
import pytest
from datetime import datetime, timezone, timedelta

os.environ["MONGODB_URI"] = "mongodb://127.0.0.1:1/"
os.environ.setdefault("APP_ENV", "development")

import conftest as _conftest
TestingSessionLocal = _conftest.TestingSessionLocal

import app.database.mongodb as _mm
import app.auth.dependencies as _ad
import app.api.products as _ap
_mm.is_mongo_connected = lambda: False
_ad.is_mongo_connected = lambda: False
_ap.is_mongo_connected = lambda: False

from app.models.tenant import Tenant, ApiKey
from app.auth.keys import (
    _parse_registry,
    _current_generation,
    verify_api_key_secret,
    SecretRegistryError,
)
from app.auth.inventory import get_api_key_inventory_sqlite


def _env(monkeypatch, secrets=None, current=None, legacy=None, prev=None, app_env="development"):
    monkeypatch.setenv("APP_ENV", app_env)
    if secrets is None:
        monkeypatch.delenv("API_KEY_SECRETS", raising=False)
    else:
        monkeypatch.setenv("API_KEY_SECRETS", secrets)
    if current is None:
        monkeypatch.delenv("API_KEY_CURRENT_GENERATION", raising=False)
    else:
        monkeypatch.setenv("API_KEY_CURRENT_GENERATION", str(current))
    if legacy is None:
        monkeypatch.delenv("API_KEY_HASH_SECRET", raising=False)
    else:
        monkeypatch.setenv("API_KEY_HASH_SECRET", legacy)
    if prev is None:
        monkeypatch.delenv("API_KEY_HASH_SECRET_PREVIOUS", raising=False)
    else:
        monkeypatch.setenv("API_KEY_HASH_SECRET_PREVIOUS", prev)


@pytest.fixture
def db():
    s = TestingSessionLocal()
    try:
        from app.models.tenant import ApiKey, Tenant
        s.query(ApiKey).delete()
        s.query(Tenant).delete()
        s.commit()
        yield s
    finally:
        s.close()


# --- Registry validation ---

def test_valid_multi_gen_registry(monkeypatch):
    _env(monkeypatch, secrets="1:a,2:b,3:c", current=3)
    reg = _parse_registry()
    assert reg == {1: "a", 2: "b", 3: "c"}
    assert _current_generation() == 3


def test_duplicate_generation(monkeypatch):
    _env(monkeypatch, secrets="1:a,1:b", current=1)
    with pytest.raises(SecretRegistryError):
        _parse_registry()


def test_malformed_registry(monkeypatch):
    _env(monkeypatch, secrets="1:a,broken", current=1)
    with pytest.raises(SecretRegistryError):
        _parse_registry()


def test_empty_registry_entry(monkeypatch):
    _env(monkeypatch, secrets="1:,2:b", current=2)
    with pytest.raises(SecretRegistryError):
        _parse_registry()


def test_missing_current_generation(monkeypatch):
    _env(monkeypatch, secrets="1:a,2:b", current=None)
    with pytest.raises(SecretRegistryError):
        _parse_registry()


def test_current_not_present(monkeypatch):
    _env(monkeypatch, secrets="1:a,2:b", current=3)
    with pytest.raises(SecretRegistryError):
        _parse_registry()


def test_invalid_generation_identifier(monkeypatch):
    _env(monkeypatch, secrets="x:a,2:b", current=2)
    with pytest.raises(SecretRegistryError):
        _parse_registry()


def test_empty_registry_string_prod(monkeypatch):
    _env(monkeypatch, secrets=None, current=None, legacy=None, app_env="production")
    with pytest.raises(SecretRegistryError):
        _parse_registry()


def test_dev_fallback_approved(monkeypatch):
    _env(monkeypatch, secrets=None, current=None, legacy=None, app_env="development")
    reg = _parse_registry()
    assert reg == {1: "dev-insecure-secret-change-me"}


def test_no_dev_fallback_staging(monkeypatch):
    _env(monkeypatch, secrets=None, current=None, legacy=None, app_env="staging")
    with pytest.raises(SecretRegistryError):
        _parse_registry()


def test_no_dev_fallback_unknown(monkeypatch):
    _env(monkeypatch, secrets=None, current=None, legacy=None, app_env="unknown")
    with pytest.raises(SecretRegistryError):
        _parse_registry()


def test_no_dev_fallback_prod(monkeypatch):
    _env(monkeypatch, secrets=None, current=None, legacy=None, app_env="production")
    with pytest.raises(SecretRegistryError):
        _parse_registry()


def test_legacy_valid(monkeypatch):
    _env(monkeypatch, secrets=None, current=None, legacy="legacysecret", app_env="production")
    reg = _parse_registry()
    assert reg == {1: "legacysecret"}


# --- Legacy optimization ---

def test_legacy_current_secret_no_rehash(monkeypatch):
    _env(monkeypatch, secrets="1:cur,2:next", current=2)
    key = "sif_testkey"
    h = hmac.new(b"next", key.encode(), hashlib.sha256).hexdigest()
    ok, rehash = verify_api_key_secret(key, h, None)
    assert ok and not rehash


def test_legacy_previous_secret_rehash(monkeypatch):
    _env(monkeypatch, secrets="1:cur,2:next", current=2, prev="prevsecret")
    key = "sif_testkey2"
    h = hmac.new(b"prevsecret", key.encode(), hashlib.sha256).hexdigest()
    ok, rehash = verify_api_key_secret(key, h, None)
    assert ok and rehash


def test_legacy_other_gen_rehash(monkeypatch):
    _env(monkeypatch, secrets="1:old,2:cur", current=2)
    key = "sif_testkey3"
    h = hmac.new(b"old", key.encode(), hashlib.sha256).hexdigest()
    ok, rehash = verify_api_key_secret(key, h, None)
    assert ok and rehash


def test_legacy_incorrect_secret(monkeypatch):
    _env(monkeypatch, secrets="1:cur,2:next", current=2)
    key = "sif_testkey4"
    h = hmac.new(b"wrong", key.encode(), hashlib.sha256).hexdigest()
    ok, rehash = verify_api_key_secret(key, h, None)
    assert not ok


# --- Inventory ---

def _make_key(db, secret, version, status="active", is_active=True, expired=False, revoked=False):
    tid = f"t-{uuid.uuid4().hex[:8]}"
    db.add(Tenant(id=tid, name="T", status="active"))
    db.commit()
    key = f"sif_{uuid.uuid4().hex}"
    h = hmac.new(secret.encode(), key.encode(), hashlib.sha256).hexdigest()
    exp = datetime.now(timezone.utc) - timedelta(days=1) if expired else (datetime.now(timezone.utc) + timedelta(days=1) if False else None)
    if expired:
        exp = datetime.now(timezone.utc) - timedelta(days=1)
    else:
        exp = None
    ak = ApiKey(
        id=f"k-{uuid.uuid4().hex[:8]}",
        tenant_id=tid,
        key_hash=h,
        key_hash_version=version,
        key_prefix=key[:12],
        name="k",
        permissions='["*"]',
        status="revoked" if revoked else "active",
        is_active=False if revoked else is_active,
        expires_at=exp,
        revoked_at=datetime.now(timezone.utc) if revoked else None,
    )
    db.add(ak)
    db.commit()
    return ak.id


def test_inventory_counts(db, monkeypatch):
    _env(monkeypatch, secrets="1:s1,2:s2", current=2)
    # gen1 active
    _make_key(db, "s1", 1)
    # gen1 revoked
    _make_key(db, "s1", 1, revoked=True)
    # gen2 active
    _make_key(db, "s2", 2)
    # legacy (None) expired
    _make_key(db, "s1", None, expired=True)
    inv = get_api_key_inventory_sqlite(db)
    assert inv["total_keys"] == 4
    assert inv["by_generation"]["1"]["total"] == 2
    assert inv["by_generation"]["1"]["revoked"] == 1
    assert inv["by_generation"]["2"]["total"] == 1
    assert inv["by_generation"]["2"]["active"] == 1
    assert inv["missing_generation_count"] == 1
    assert inv["current_generation_count"] == 1
    assert inv["older_generation_count"] == 2


def test_inventory_no_modify(db, monkeypatch):
    _env(monkeypatch, secrets="1:s1", current=1)
    _make_key(db, "s1", 1)
    before = db.query(ApiKey).count()
    inv = get_api_key_inventory_sqlite(db)
    after = db.query(ApiKey).count()
    assert before == after


def test_inventory_no_secrets(db, monkeypatch):
    _env(monkeypatch, secrets="1:s1", current=1)
    _make_key(db, "s1", 1)
    inv = get_api_key_inventory_sqlite(db)
    # ensure no hash/secret fields
    import json
    s = json.dumps(inv)
    assert "key_hash" not in s
    assert "s1" not in s
