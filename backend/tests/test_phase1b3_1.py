import os
import uuid
import hmac
import hashlib
import pytest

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
    verify_api_key_secret,
    current_generation,
    _parse_registry,
)


def _env(monkeypatch, secrets, current):
    monkeypatch.setenv("API_KEY_SECRETS", secrets)
    monkeypatch.setenv("API_KEY_CURRENT_GENERATION", str(current))
    monkeypatch.delenv("API_KEY_HASH_SECRET", raising=False)
    monkeypatch.delenv("API_KEY_HASH_SECRET_PREVIOUS", raising=False)


def _make_key(db, secret, version):
    tid = f"t-{uuid.uuid4().hex[:8]}"
    db.add(Tenant(id=tid, name="T", status="active"))
    db.commit()
    key = f"sif_{uuid.uuid4().hex}"
    h = hmac.new(secret.encode(), key.encode(), hashlib.sha256).hexdigest()
    ak = ApiKey(
        id=f"k-{uuid.uuid4().hex[:8]}",
        tenant_id=tid,
        key_hash=h,
        key_hash_version=version,
        key_prefix=key[:12],
        name="k",
        permissions='["catalogue:read","catalogue:write"]',
        status="active",
        is_active=True,
    )
    db.add(ak)
    db.commit()
    return tid, key, ak.id


@pytest.fixture
def db():
    s = TestingSessionLocal()
    try:
        yield s
    finally:
        s.close()


def test_gen_a_verification(db, monkeypatch):
    _env(monkeypatch, "1:secretA", 1)
    tid, key, kid = _make_key(db, "secretA", 1)
    ak = db.query(ApiKey).filter(ApiKey.id == kid).first()
    ok, rehash = verify_api_key_secret(key, ak.key_hash, ak.key_hash_version)
    assert ok and not rehash


def test_rotation_a_to_b(db, monkeypatch):
    # current B, previous A available via registry
    _env(monkeypatch, "1:secretA,2:secretB", 2)
    tid, key, kid = _make_key(db, "secretA", 1)
    ak = db.query(ApiKey).filter(ApiKey.id == kid).first()
    ok, rehash = verify_api_key_secret(key, ak.key_hash, ak.key_hash_version)
    assert ok and rehash


def test_rotation_a_to_b_to_c_inactive_a(db, monkeypatch):
    # A key still hashed with A, registry has A,B,C current C
    _env(monkeypatch, "1:secretA,2:secretB,3:secretC", 3)
    tid, key, kid = _make_key(db, "secretA", 1)
    ak = db.query(ApiKey).filter(ApiKey.id == kid).first()
    ok, rehash = verify_api_key_secret(key, ak.key_hash, ak.key_hash_version)
    assert ok and rehash


def test_b_key_after_c(db, monkeypatch):
    _env(monkeypatch, "1:secretA,2:secretB,3:secretC", 3)
    tid, key, kid = _make_key(db, "secretB", 2)
    ak = db.query(ApiKey).filter(ApiKey.id == kid).first()
    ok, rehash = verify_api_key_secret(key, ak.key_hash, ak.key_hash_version)
    assert ok and rehash


def test_new_keys_use_current_c(db, monkeypatch):
    _env(monkeypatch, "1:secretA,2:secretB,3:secretC", 3)
    import app.auth.keys as k
    # hash_api_key uses current generation
    assert k.current_generation() == 3
    h = k.hash_api_key("sif_testkey")
    # verify it matches gen 3 secret
    computed = __import__("hmac").new(b"secretC", b"sif_testkey", __import__("hashlib").sha256).hexdigest()
    assert h == computed


def test_auto_migration_a_to_c(db, monkeypatch):
    _env(monkeypatch, "1:secretA,2:secretB,3:secretC", 3)
    tid, key, kid = _make_key(db, "secretA", 1)
    ak = db.query(ApiKey).filter(ApiKey.id == kid).first()
    ok, rehash = verify_api_key_secret(key, ak.key_hash, ak.key_hash_version)
    assert ok and rehash
    # simulate rehash
    import app.auth.keys as k
    new_hash = k.hash_api_key(key)
    # conditional update
    rows = db.query(ApiKey).filter(ApiKey.id == kid, ApiKey.key_hash == ak.key_hash).update(
        {"key_hash": new_hash, "key_hash_version": 3}, synchronize_session=False
    )
    db.commit()
    assert rows == 1
    ak2 = db.query(ApiKey).filter(ApiKey.id == kid).first()
    assert ak2.key_hash_version == 3


def test_inactive_a_remains_valid_while_configured(db, monkeypatch):
    _env(monkeypatch, "1:secretA,2:secretB,3:secretC", 3)
    tid, key, kid = _make_key(db, "secretA", 1)
    ak = db.query(ApiKey).filter(ApiKey.id == kid).first()
    ok, rehash = verify_api_key_secret(key, ak.key_hash, ak.key_hash_version)
    assert ok  # A still in registry


def test_removing_a_causes_failure(db, monkeypatch):
    # registry without A
    _env(monkeypatch, "2:secretB,3:secretC", 3)
    tid, key, kid = _make_key(db, "secretA", 1)
    ak = db.query(ApiKey).filter(ApiKey.id == kid).first()
    ok, rehash = verify_api_key_secret(key, ak.key_hash, ak.key_hash_version)
    assert not ok


def test_unknown_generation_fail_closed(db, monkeypatch):
    _env(monkeypatch, "1:secretA,2:secretB,3:secretC", 3)
    tid, key, kid = _make_key(db, "secretA", 999)
    ak = db.query(ApiKey).filter(ApiKey.id == kid).first()
    # force version 999 in db
    ak.key_hash_version = 999
    db.commit()
    ok, rehash = verify_api_key_secret(key, ak.key_hash, ak.key_hash_version)
    assert not ok


def test_missing_generation_legacy_compat(db, monkeypatch):
    # legacy unversioned, hashed with current secret
    _env(monkeypatch, "1:secretA,2:secretB,3:secretC", 3)
    tid, key, kid = _make_key(db, "secretC", None)
    ak = db.query(ApiKey).filter(ApiKey.id == kid).first()
    ok, rehash = verify_api_key_secret(key, ak.key_hash, ak.key_hash_version)
    # legacy tries current (C) first -> match, rehash True (to record gen)
    assert ok


def test_incorrect_generation_metadata(db, monkeypatch):
    _env(monkeypatch, "1:secretA,2:secretB,3:secretC", 3)
    # key hashed with secretA but metadata says version 2
    tid, key, kid = _make_key(db, "secretA", 2)
    ak = db.query(ApiKey).filter(ApiKey.id == kid).first()
    ok, rehash = verify_api_key_secret(key, ak.key_hash, ak.key_hash_version)
    assert not ok


def test_concurrent_rehash_conditional(db, monkeypatch):
    _env(monkeypatch, "1:secretA,2:secretB,3:secretC", 3)
    tid, key, kid = _make_key(db, "secretA", 1)
    ak = db.query(ApiKey).filter(ApiKey.id == kid).first()
    old_hash = ak.key_hash
    # first update succeeds
    r1 = db.query(ApiKey).filter(ApiKey.id == kid, ApiKey.key_hash == old_hash).update(
        {"key_hash": "newhash1", "key_hash_version": 3}, synchronize_session=False
    )
    db.commit()
    # second update with stale old_hash fails
    r2 = db.query(ApiKey).filter(ApiKey.id == kid, ApiKey.key_hash == old_hash).update(
        {"key_hash": "newhash2", "key_hash_version": 3}, synchronize_session=False
    )
    db.commit()
    assert r1 == 1
    assert r2 == 0


def test_revoked_expired_during_rotation(db, monkeypatch):
    _env(monkeypatch, "1:secretA,2:secretB,3:secretC", 3)
    from app.auth.keys import is_key_usable
    from datetime import datetime, timezone, timedelta
    tid, key, kid = _make_key(db, "secretA", 1)
    ak = db.query(ApiKey).filter(ApiKey.id == kid).first()
    ak.status = "revoked"
    ak.is_active = False
    ak.revoked_at = datetime.now(timezone.utc)
    db.commit()
    assert not is_key_usable(ak)


def test_invalid_registry_config(monkeypatch):
    monkeypatch.setenv("API_KEY_SECRETS", "garbage")
    monkeypatch.setenv("API_KEY_CURRENT_GENERATION", "1")
    monkeypatch.delenv("API_KEY_HASH_SECRET", raising=False)
    monkeypatch.setenv("APP_ENV", "development")
    with pytest.raises(Exception):
        _parse_registry()


def test_missing_current_secret_prod(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("API_KEY_SECRETS", raising=False)
    monkeypatch.delenv("API_KEY_HASH_SECRET", raising=False)
    monkeypatch.delenv("API_KEY_HASH_SECRET_PREVIOUS", raising=False)
    with pytest.raises(RuntimeError):
        _parse_registry()
