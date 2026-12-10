import os
import sys
import argparse

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv
load_dotenv()

from app.database.connection import SessionLocal, Base, engine
from app.models.tenant import Tenant, ApiKey
from app.auth.keys import generate_api_key, current_generation
from app.database.mongodb import is_mongo_connected, get_tenant_collection, get_api_key_collection
from datetime import datetime, timezone


def provision(name: str, key_name: str = "default"):
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    tenant_id = None
    try:
        import uuid
        tenant_id = str(uuid.uuid4())
        tenant = Tenant(id=tenant_id, name=name, status="active")
        db.add(tenant)
        db.commit()

        full_key, prefix, key_hash = generate_api_key()
        api_key = ApiKey(
            id=str(uuid.uuid4()),
            tenant_id=tenant_id,
            key_hash=key_hash,
            key_hash_version=current_generation(),
            key_prefix=prefix,
            name=key_name,
            permissions='["catalogue:read", "catalogue:write"]',
            status="active",
            is_active=True,
        )
        db.add(api_key)
        db.commit()

        # Mongo mirror
        if is_mongo_connected():
            tc = get_tenant_collection()
            if tc is not None:
                tc.insert_one({"id": tenant_id, "name": name, "status": "active", "created_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc)})
            akc = get_api_key_collection()
            if akc is not None:
                akc.insert_one({
                    "id": api_key.id,
                    "tenant_id": tenant_id,
                    "key_hash": key_hash,
                    "key_hash_version": current_generation(),
                    "key_prefix": prefix,
                    "name": key_name,
                    "permissions": '["catalogue:read", "catalogue:write"]',
                    "status": "active",
                    "is_active": True,
                    "created_at": datetime.now(timezone.utc),
                    "expires_at": None,
                    "revoked_at": None,
                    "last_used_at": None,
                })

        print("Tenant created:", tenant_id)
        print("API key (shown once):", full_key)
        print("Store this key securely. It will not be shown again.")
    except Exception as e:
        db.rollback()
        print("Provisioning failed:", e)
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", required=True, help="Tenant name")
    parser.add_argument("--key-name", default="default", help="API key name")
    args = parser.parse_args()
    provision(args.name, args.key_name)
