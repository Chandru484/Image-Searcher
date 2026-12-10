import os
import secrets
import hashlib
import hmac
import json
from datetime import datetime, timezone
from typing import Optional, Tuple, Dict, List

from app.models.tenant import Tenant, ApiKey

KEY_PREFIX = "sif_"
ALLOWED_DEV_ENVS = {"development", "local", "test"}


class SecretRegistryError(RuntimeError):
    """Raised when API-key secret configuration is invalid."""


def is_dev_environment() -> bool:
    env = os.getenv("APP_ENV", "development").strip().lower()
    return env in ALLOWED_DEV_ENVS


def _is_dev_env() -> bool:
    return is_dev_environment()


def _parse_registry() -> Dict[int, str]:
    raw = os.getenv("API_KEY_SECRETS", "").strip()
    if raw:
        registry: Dict[int, str] = {}
        seen: set = set()
        for part in raw.split(","):
            part = part.strip()
            if not part:
                raise SecretRegistryError("Empty entry in API_KEY_SECRETS")
            if ":" not in part:
                raise SecretRegistryError("Malformed entry in API_KEY_SECRETS (missing ':')")
            ver_str, secret = part.split(":", 1)
            ver_str = ver_str.strip()
            secret = secret.strip()
            if not ver_str or not secret:
                raise SecretRegistryError("Empty generation or secret in API_KEY_SECRETS")
            try:
                ver = int(ver_str)
            except ValueError:
                raise SecretRegistryError("Invalid generation identifier in API_KEY_SECRETS")
            if ver in registry or ver in seen:
                raise SecretRegistryError("Duplicate generation in API_KEY_SECRETS")
            seen.add(ver)
            registry[ver] = secret
        # current generation is mandatory when registry is configured
        cur_raw = os.getenv("API_KEY_CURRENT_GENERATION", "").strip()
        if not cur_raw:
            raise SecretRegistryError("API_KEY_CURRENT_GENERATION is required when API_KEY_SECRETS is set")
        try:
            cur = int(cur_raw)
        except ValueError:
            raise SecretRegistryError("Invalid API_KEY_CURRENT_GENERATION")
        if cur not in registry:
            raise SecretRegistryError("API_KEY_CURRENT_GENERATION is not present in registry")
        return registry
    # Legacy mode
    secret = os.getenv("API_KEY_HASH_SECRET", "").strip()
    if not secret:
        if _is_dev_env():
            secret = "dev-insecure-secret-change-me"
        else:
            raise SecretRegistryError("API_KEY_HASH_SECRET or API_KEY_SECRETS is required")
    if not secret:
        raise SecretRegistryError("API_KEY_HASH_SECRET must not be empty")
    return {1: secret}


def _current_generation() -> int:
    raw = os.getenv("API_KEY_CURRENT_GENERATION", "").strip()
    if raw:
        try:
            return int(raw)
        except ValueError:
            raise SecretRegistryError("Invalid API_KEY_CURRENT_GENERATION")
    reg = _parse_registry()
    # Only legacy single-secret mode may omit current generation
    if len(reg) == 1 and 1 in reg and not os.getenv("API_KEY_SECRETS", "").strip():
        return 1
    raise SecretRegistryError("API_KEY_CURRENT_GENERATION is required")


def _previous_secret_legacy() -> Optional[str]:
    secret = os.getenv("API_KEY_HASH_SECRET_PREVIOUS", "").strip()
    return secret or None


def _registry() -> Dict[int, str]:
    return _parse_registry()


def _secret_for_generation(gen) -> Optional[str]:
    if gen is None:
        return None
    reg = _registry()
    try:
        g = int(gen)
    except (TypeError, ValueError):
        return None
    return reg.get(g)


def generate_api_key() -> Tuple[str, str, str]:
    token = secrets.token_urlsafe(32)
    full_key = f"{KEY_PREFIX}{token}"
    prefix = full_key[:12]
    digest = hash_api_key(full_key)
    return full_key, prefix, digest


def hash_api_key(key: str) -> str:
    gen = _current_generation()
    secret = _secret_for_generation(gen)
    if secret is None:
        if _is_dev_env():
            secret = "dev-insecure-secret-change-me"
        else:
            raise SecretRegistryError("No secret configured for current generation")
    return hmac.new(secret.encode("utf-8"), key.encode("utf-8"), hashlib.sha256).hexdigest()


def current_generation() -> int:
    return _current_generation()


def verify_api_key_secret(key: str, stored_hash: str, stored_version) -> Tuple[bool, bool]:
    """Return (ok, needs_rehash)."""
    # Legacy unversioned: try current first, then other registry generations, then legacy previous.
    if stored_version is None:
        cur_gen = _current_generation()
        # Try current generation secret
        cur_secret = _secret_for_generation(cur_gen)
        if cur_secret:
            computed = hmac.new(cur_secret.encode("utf-8"), key.encode("utf-8"), hashlib.sha256).hexdigest()
            if secrets.compare_digest(computed, stored_hash):
                return True, False
        # Try other configured generations (upgrade needed)
        for gen, secret in _registry().items():
            if gen == cur_gen:
                continue
            computed = hmac.new(secret.encode("utf-8"), key.encode("utf-8"), hashlib.sha256).hexdigest()
            if secrets.compare_digest(computed, stored_hash):
                return True, True
        # Legacy previous secret env
        prev = _previous_secret_legacy()
        if prev:
            computed = hmac.new(prev.encode("utf-8"), key.encode("utf-8"), hashlib.sha256).hexdigest()
            if secrets.compare_digest(computed, stored_hash):
                return True, True
        return False, False

    # Known version: must exist in registry
    try:
        gen = int(stored_version)
    except (TypeError, ValueError):
        return False, False
    secret = _secret_for_generation(gen)
    if secret is None:
        return False, False
    computed = hmac.new(secret.encode("utf-8"), key.encode("utf-8"), hashlib.sha256).hexdigest()
    if not secrets.compare_digest(computed, stored_hash):
        return False, False
    needs = gen != _current_generation()
    return True, needs


def is_key_usable(api_key) -> bool:
    def get(k, default=None):
        if isinstance(api_key, dict):
            return api_key.get(k, default)
        return getattr(api_key, k, default)

    if not get("is_active", True) or get("status") != "active":
        return False
    if get("revoked_at") is not None:
        return False
    exp = get("expires_at")
    if exp is not None:
        now = datetime.now(timezone.utc)
        if isinstance(exp, str):
            return True
        if getattr(exp, "tzinfo", None) is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < now:
            return False
    return True


def parse_permissions(raw) -> list:
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    try:
        val = json.loads(raw)
        return val if isinstance(val, list) else []
    except Exception:
        return []


def has_permission(api_key, permission: str) -> bool:
    raw = api_key.get("permissions") if isinstance(api_key, dict) else getattr(api_key, "permissions", None)
    perms = parse_permissions(raw)
    if "*" in perms or "admin" in perms:
        return True
    return permission in perms
