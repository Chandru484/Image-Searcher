from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, Float, DateTime, Boolean
from app.database.connection import Base


class SavedProduct(Base):
    __tablename__ = "saved_products"

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(String(36), nullable=True, index=True)
    product_name = Column(String(255), nullable=False, index=True)
    brand = Column(String(255), nullable=True, index=True)
    category = Column(String(100), nullable=False, index=True)
    image_url = Column(String(1024), nullable=False)
    local_image_path = Column(String(1024), nullable=True)
    thumbnail_url = Column(String(1024), nullable=True)
    source = Column(String(100), nullable=False)
    source_url = Column(String(1024), nullable=True)
    license = Column(String(255), nullable=True)
    creator = Column(String(255), nullable=True)
    match_type = Column(String(50), nullable=True)
    relevance = Column(Float, nullable=True)
    is_unbranded = Column(Boolean, default=False, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
