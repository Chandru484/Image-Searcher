import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, String, DateTime, Text, Boolean, Integer
from app.database.connection import Base


def _uuid() -> str:
    return str(uuid.uuid4())


class Tenant(Base):
    __tablename__ = "tenants"

    id = Column(String(36), primary_key=True, default=_uuid)
    name = Column(String(255), nullable=False)
    status = Column(String(32), nullable=False, default="active")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)


class ApiKey(Base):
    __tablename__ = "api_keys"

    id = Column(String(36), primary_key=True, default=_uuid)
    tenant_id = Column(String(36), nullable=False, index=True)
    key_hash = Column(String(128), nullable=False, unique=True)
    key_hash_version = Column(Integer, nullable=True)
    key_prefix = Column(String(16), nullable=False, index=True)
    name = Column(String(255), nullable=True)
    permissions = Column(Text, nullable=True)  # JSON list
    status = Column(String(32), nullable=False, default="active")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    expires_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)
    last_used_at = Column(DateTime, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
