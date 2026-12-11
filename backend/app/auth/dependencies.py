import os
import logging
from typing import Optional
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.database.mongodb import is_mongo_connected
from app.models.tenant import Tenant, ApiKey
from app.auth.keys import (
    hash_api_key,
    verify_api_key_secret,
    is_key_usable,
    has_permission,
    is_dev_environment,
    current_generation,
)

logger = logging.getLogger("store_image_finder.auth")

DEV_TENANT_ID = "dev-tenant"
LEGACY_TENANT_ID = "legacy-tenant"
ALLOWED_DEV_ENVS = {"development", "local", "test"}


def api_keys_enabled() -> bool:
    raw = os.getenv("API_KEYS_ENABLED", "true").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _env() -> str:
    return os.getenv("APP_ENV", "development").strip().lower()


def _dev_bypass_allowed() -> bool:
    if not is_dev_environment():
        return False
    if _env() == "production":
        return False
    return True


def _lookup_key_sqlite(db: Session, key_hash: str) -> Optional[ApiKey]:
    return db.query(ApiKey).filter(ApiKey.key_hash == key_hash).first()


def _lookup_tenant_sqlite(db: Session, tenant_id: str) -> Optional[Tenant]:
    return db.query(Tenant).filter(Tenant.id == tenant_id).first()


def _get_or_create_dev_tenant_sqlite(db: Session) -> Tenant:
    t = db.query(Tenant).filter(Tenant.id == DEV_TENANT_ID).first()
    if not t:
        t = Tenant(id=DEV_TENANT_ID, name="Development Tenant", status="active")
        db.add(t)
        db.commit()
        db.refresh(t)
    return t


def _record_auth_failure(request: Request) -> None:
    """Count a failed authentication attempt against the client-IP bucket.

    No-op unless RATE_LIMIT_ENABLED. Raises RateLimitExceeded (-> HTTP 429)
    when the ip:auth_fail bucket is exhausted; otherwise returns so the
    normal 401 path continues. Never logs key material.
    """
    try:
        from app.services.rate_limiter import (
            RateLimitExceeded,
            WINDOW_SECONDS,
            _limits,
            _raise_or_shadow,
            client_ip,
            enabled,
            limiter,
        )
        if not enabled():
            return
        ip = client_ip(request)
        bucket = f"ip:{ip}:auth_fail"
        ok, retry = limiter.check_many([(bucket, _limits()["auth_fail"], WINDOW_SECONDS)])
        if not ok:
            _raise_or_shadow(bucket, retry, request.url.path)
    except RateLimitExceeded:
        raise
    except Exception:
        # Rate limiting must never break authentication itself.
        pass


def extract_api_key(request: Request) -> Optional[str]:
    return request.headers.get("X-API-Key") or request.headers.get("x-api-key")


def _record_to_dict_sqlite(ak: ApiKey) -> dict:
    return {
        "id": ak.id,
        "tenant_id": ak.tenant_id,
        "key_hash": ak.key_hash,
        "key_hash_version": ak.key_hash_version,
        "status": ak.status,
        "is_active": ak.is_active,
        "expires_at": ak.expires_at,
        "revoked_at": ak.revoked_at,
        "permissions": ak.permissions,
    }


async def get_current_api_key(request: Request, db: Session = Depends(get_db)):
    if not api_keys_enabled():
        if not _dev_bypass_allowed():
            raise HTTPException(status_code=503, detail="Authentication disabled in this environment")
        return None
    key = extract_api_key(request)
    if not key:
        raise HTTPException(status_code=401, detail="Missing API key")
    # Build candidate hashes for every configured generation plus legacy previous.
    from app.auth.keys import _registry, _previous_secret_legacy
    import hmac, hashlib
    candidate_hashes = []
    for gen, secret in _registry().items():
        candidate_hashes.append(hmac.new(secret.encode("utf-8"), key.encode("utf-8"), hashlib.sha256).hexdigest())
    prev = _previous_secret_legacy()
    if prev:
        candidate_hashes.append(hmac.new(prev.encode("utf-8"), key.encode("utf-8"), hashlib.sha256).hexdigest())
    # de-dupe while preserving order
    seen = set()
    uniq = []
    for h in candidate_hashes:
        if h not in seen:
            seen.add(h)
            uniq.append(h)
    candidate_hashes = uniq

    api_key = None
    tenant = None
    if is_mongo_connected():
        from app.database.mongodb import get_api_key_by_hash_mongo, get_tenant_by_id_mongo, update_api_key_hash_mongo
        for ch in candidate_hashes:
            ak = get_api_key_by_hash_mongo(ch)
            if ak:
                api_key = ak
                break
        if api_key:
            ok, needs_rehash = verify_api_key_secret(key, api_key.get("key_hash"), api_key.get("key_hash_version"))
            if not ok:
                api_key = None
            else:
                t = get_tenant_by_id_mongo(api_key.get("tenant_id"))
                tenant = t
                if needs_rehash:
                    new_hash = hash_api_key(key)
                    try:
                        update_api_key_hash_mongo(api_key.get("id"), new_hash, current_generation(), api_key.get("key_hash"), api_key.get("key_hash_version"))
                        api_key["key_hash"] = new_hash
                        api_key["key_hash_version"] = current_generation()
                    except Exception:
                        pass
    else:
        # SQLite: try candidate hashes
        for ch in candidate_hashes:
            ak = _lookup_key_sqlite(db, ch)
            if ak:
                api_key = ak
                break
        if api_key:
            ok, needs_rehash = verify_api_key_secret(key, api_key.key_hash, api_key.key_hash_version)
            if not ok:
                api_key = None
            else:
                t = _lookup_tenant_sqlite(db, api_key.tenant_id)
                tenant = {"id": t.id, "name": t.name, "status": t.status} if t else None
                if needs_rehash:
                    new_hash = hash_api_key(key)
                    try:
                        # conditional update
                        from sqlalchemy import and_
                        old_hash = api_key.key_hash
                        old_ver = api_key.key_hash_version
                        q = db.query(ApiKey).filter(ApiKey.id == api_key.id, ApiKey.key_hash == old_hash)
                        if old_ver is None:
                            q = q.filter(ApiKey.key_hash_version.is_(None))
                        else:
                            q = q.filter(ApiKey.key_hash_version == old_ver)
                        rows = q.update({"key_hash": new_hash, "key_hash_version": current_generation()}, synchronize_session=False)
                        db.commit()
                        if rows == 0:
                            # another request already migrated; reload
                            pass
                        api_key.key_hash = new_hash
                        api_key.key_hash_version = current_generation()
                    except Exception:
                        db.rollback()
                api_key = _record_to_dict_sqlite(api_key)

    if not api_key:
        _record_auth_failure(request)
        raise HTTPException(status_code=401, detail="Invalid API key")
    if not is_key_usable(api_key):
        _record_auth_failure(request)
        raise HTTPException(status_code=401, detail="API key revoked or expired")
    if not tenant or tenant.get("status") != "active":
        _record_auth_failure(request)
        raise HTTPException(status_code=401, detail="Tenant inactive")

    # update last used
    try:
        if is_mongo_connected():
            from app.database.mongodb import update_api_key_last_used_mongo
            update_api_key_last_used_mongo(api_key["id"])
        else:
            akrow = db.query(ApiKey).filter(ApiKey.id == api_key["id"]).first()
            if akrow:
                from datetime import datetime, timezone
                akrow.last_used_at = datetime.now(timezone.utc)
                db.commit()
    except Exception:
        pass

    return {"api_key": api_key, "tenant": tenant}


async def get_current_tenant(request: Request, db: Session = Depends(get_db)):
    if not api_keys_enabled():
        if not _dev_bypass_allowed():
            raise HTTPException(status_code=503, detail="Authentication disabled in this environment")
        if os.getenv("APP_ENV", "development").lower() == "production":
            raise HTTPException(status_code=503, detail="Authentication disabled in production")
        tenant = _get_or_create_dev_tenant_sqlite(db)
        return {"id": tenant.id, "name": tenant.name, "status": tenant.status}
    ctx = await get_current_api_key(request, db)
    return ctx["tenant"]


def require_permission(permission: str):
    async def _dep(request: Request, db: Session = Depends(get_db)):
        if not api_keys_enabled():
            if not _dev_bypass_allowed():
                raise HTTPException(status_code=503, detail="Authentication disabled in this environment")
            return {"api_key": None, "tenant": {"id": DEV_TENANT_ID, "name": "Development Tenant", "status": "active"}}
        ctx = await get_current_api_key(request, db)
        if not has_permission(ctx["api_key"], permission):
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return ctx
    return _dep
