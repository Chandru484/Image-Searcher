from datetime import datetime, timezone
from typing import Dict, Any


def _expired(exp) -> bool:
    if exp is None:
        return False
    if isinstance(exp, str):
        return False
    now = datetime.now(timezone.utc)
    if getattr(exp, "tzinfo", None) is None:
        exp = exp.replace(tzinfo=timezone.utc)
    return exp < now


def _classify(status, is_active, revoked_at, expires_at) -> str:
    if revoked_at is not None or status == "revoked":
        return "revoked"
    if not is_active or status != "active":
        return "inactive"
    if _expired(expires_at):
        return "expired"
    return "active"


def get_api_key_inventory_sqlite(db) -> Dict[str, Any]:
    from app.models.tenant import ApiKey
    from app.auth.keys import current_generation

    cur = current_generation()
    buckets: Dict[str, Dict[str, int]] = {}
    missing = 0
    older = 0
    current_count = 0

    rows = db.query(ApiKey).all()
    for r in rows:
        gen_key = "legacy" if r.key_hash_version is None else str(r.key_hash_version)
        bucket = buckets.setdefault(gen_key, {"total": 0, "active": 0, "revoked": 0, "expired": 0, "inactive": 0})
        bucket["total"] += 1
        cat = _classify(r.status, r.is_active, r.revoked_at, r.expires_at)
        if cat in bucket:
            bucket[cat] += 1
        else:
            bucket[cat] = bucket.get(cat, 0) + 1

        if r.key_hash_version is None:
            missing += 1
        else:
            try:
                if int(r.key_hash_version) == cur:
                    current_count += 1
                elif int(r.key_hash_version) < cur:
                    older += 1
            except (TypeError, ValueError):
                missing += 1

    return {
        "current_generation": cur,
        "by_generation": buckets,
        "missing_generation_count": missing,
        "current_generation_count": current_count,
        "older_generation_count": older,
        "total_keys": len(rows),
    }


def get_api_key_inventory_mongo() -> Dict[str, Any]:
    from app.database.mongodb import get_api_key_collection
    from app.auth.keys import current_generation

    coll = get_api_key_collection()
    cur = current_generation()
    buckets: Dict[str, Dict[str, int]] = {}
    missing = 0
    older = 0
    current_count = 0
    total = 0

    if coll is None:
        return {
            "current_generation": cur,
            "by_generation": {},
            "missing_generation_count": 0,
            "current_generation_count": 0,
            "older_generation_count": 0,
            "total_keys": 0,
        }

    try:
        for doc in coll.find({}):
            total += 1
            ver = doc.get("key_hash_version")
            gen_key = "legacy" if ver is None else str(ver)
            bucket = buckets.setdefault(gen_key, {"total": 0, "active": 0, "revoked": 0, "expired": 0, "inactive": 0})
            bucket["total"] += 1
            cat = _classify(doc.get("status"), doc.get("is_active", True), doc.get("revoked_at"), doc.get("expires_at"))
            if cat in bucket:
                bucket[cat] += 1
            else:
                bucket[cat] = bucket.get(cat, 0) + 1

            if ver is None:
                missing += 1
            else:
                try:
                    if int(ver) == cur:
                        current_count += 1
                    elif int(ver) < cur:
                        older += 1
                except (TypeError, ValueError):
                    missing += 1
    except Exception:
        pass

    return {
        "current_generation": cur,
        "by_generation": buckets,
        "missing_generation_count": missing,
        "current_generation_count": current_count,
        "older_generation_count": older,
        "total_keys": total,
    }
