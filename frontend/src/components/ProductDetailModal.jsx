import React, { useState } from "react";
import { X, ExternalLink, ShieldCheck, User, ImageOff } from "lucide-react";
import { proxiedImageUrl } from "../services/api";

export default function ProductDetailModal({ item, onClose }) {
  const [imgErr, setImgErr] = useState(false);
  const [srcIndex, setSrcIndex] = useState(0);

  if (!item) return null;

  const imageSources = item.image_url
    ? [proxiedImageUrl(item.image_url), item.image_url]
    : [];
  const currentSrc = imageSources[srcIndex] || "";

  const handleImageError = () => {
    if (srcIndex + 1 < imageSources.length) {
      setSrcIndex(srcIndex + 1);
    } else {
      setImgErr(true);
    }
  };

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal-content" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h2 className="modal-title">Product Details & Attribution</h2>
          <button
            type="button"
            className="clear-btn"
            onClick={onClose}
            title="Close"
          >
            <X size={20} />
          </button>
        </div>

        <div className="modal-body">
          <div className="modal-img-wrap">
            {!imgErr && currentSrc ? (
              <img
                src={currentSrc}
                alt={item.product_name}
                style={{
                  maxWidth: "100%",
                  maxHeight: "100%",
                  objectFit: "contain",
                }}
                onError={handleImageError}
              />
            ) : (
              <div className="image-fallback">
                <ImageOff size={36} />
                <span>Could not load full resolution preview</span>
              </div>
            )}
          </div>

          <div style={{ marginBottom: "1rem" }}>
            {item.is_unbranded ? (
              <div className="card-brand" style={{ fontSize: "0.85rem", color: "#059669" }}>
                ✓ Unbranded Commodity (No Brand Name)
              </div>
            ) : (
              item.brand && (
                <div className="card-brand" style={{ fontSize: "0.85rem" }}>
                  Brand: {item.brand}
                </div>
              )
            )}
            <h3 style={{ fontSize: "1.15rem", fontWeight: 700, color: "#0f172a" }}>
              {item.product_name}
            </h3>
            <span className="card-category" style={{ marginTop: "0.35rem" }}>
              {item.category}
            </span>
          </div>

          <div
            style={{
              background: "#f8fafc",
              border: "1px solid #e2e8f0",
              borderRadius: "0.5rem",
              padding: "0.85rem",
              display: "flex",
              flexDirection: "column",
              gap: "0.5rem",
              fontSize: "0.85rem",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <strong style={{ color: "#475569" }}>Source Provider:</strong>
              <span style={{ display: "flex", alignItems: "center", gap: "0.35rem" }}>
                <ShieldCheck size={14} color="#059669" />
                {item.source}
              </span>
            </div>

            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <strong style={{ color: "#475569" }}>Match Type:</strong>
              <span>{item.match_type}</span>
            </div>

            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <strong style={{ color: "#475569" }}>Relevance:</strong>
              <span>{Math.round((item.relevance || 0.5) * 100)}%</span>
            </div>

            {item.license && (
              <div style={{ display: "flex", justifyContent: "space-between" }}>
                <strong style={{ color: "#475569" }}>License:</strong>
                <span style={{ textAlign: "right", maxWidth: "60%" }}>{item.license}</span>
              </div>
            )}

            {item.creator && (
              <div style={{ display: "flex", justifyContent: "space-between" }}>
                <strong style={{ color: "#475569" }}>Contributor / Author:</strong>
                <span style={{ display: "flex", alignItems: "center", gap: "0.35rem" }}>
                  <User size={13} color="#64748b" />
                  {item.creator}
                </span>
              </div>
            )}
          </div>
        </div>

        <div className="modal-footer">
          {item.source_url && (
            <a
              href={item.source_url}
              target="_blank"
              rel="noopener noreferrer"
              className="btn-secondary"
              style={{ flex: "none" }}
            >
              <ExternalLink size={15} />
              <span>Open Provider Page</span>
            </a>
          )}
          <button
            type="button"
            className="search-btn"
            style={{ padding: "0.5rem 1.25rem", fontSize: "0.85rem" }}
            onClick={onClose}
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
