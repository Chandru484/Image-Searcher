import React, { useState } from "react";
import { proxiedImageUrl } from "../services/api";
import {
  ExternalLink,
  Bookmark,
  Check,
  ImageOff,
  Maximize2,
  ShieldCheck,
  User,
} from "lucide-react";

export default function ImageCard({
  item,
  isSaved,
  onSave,
  onViewDetails,
}) {
  const [imgError, setImgError] = useState(false);
  const [srcIndex, setSrcIndex] = useState(0);
  const [saving, setSaving] = useState(false);

  // Try the backend proxy first, then the original URL, then show the fallback.
  const rawSrc = item.thumbnail_url || item.image_url;
  const imageSources = [];
  if (rawSrc && !rawSrc.startsWith("data:")) {
    imageSources.push(proxiedImageUrl(rawSrc));
    imageSources.push(rawSrc);
  }
  const currentSrc = imageSources[srcIndex] || "";

  const handleImageError = () => {
    if (srcIndex + 1 < imageSources.length) {
      setSrcIndex(srcIndex + 1);
    } else {
      setImgError(true);
    }
  };

  const getMatchBadgeClass = (matchType) => {
    switch (matchType) {
      case "exact_product":
        return "badge-exact";
      case "same_brand":
        return "badge-brand";
      case "category_match":
        return "badge-category";
      default:
        return "badge-generic";
    }
  };

  const getMatchLabel = (matchType) => {
    switch (matchType) {
      case "exact_product":
        return "Exact Match";
      case "same_brand":
        return "Same Brand";
      case "category_match":
        return "Category Match";
      default:
        return "Generic";
    }
  };

  const handleSaveClick = async () => {
    if (isSaved || saving) return;
    setSaving(true);
    try {
      await onSave(item);
    } finally {
      setSaving(false);
    }
  };

  const relevancePct = Math.round((item.relevance || 0.5) * 100);

  return (
    <div className="product-card">
      <div className="card-image-wrap">
        {!imgError && currentSrc ? (
          <img
            src={currentSrc}
            alt={item.product_name}
            className="product-img"
            loading="lazy"
            onError={handleImageError}
            onClick={() => onViewDetails(item)}
            style={{ cursor: "pointer" }}
            title="Click to view full image and attribution"
          />
        ) : (
          <div className="image-fallback">
            <ImageOff size={32} />
            <span>Image preview unavailable</span>
          </div>
        )}

        <div className={`match-badge ${getMatchBadgeClass(item.match_type)}`}>
          {getMatchLabel(item.match_type)}
        </div>

        {item.is_unbranded && (
          <div
            className="match-badge badge-unbranded"
            style={{ top: "auto", bottom: "0.65rem", left: "0.65rem" }}
            title="Authentic product photo without commercial brand packaging"
          >
            ✓ No Brand / Commodity
          </div>
        )}

        <div className="relevance-pill" title={`Calculated relevance score: ${item.relevance}`}>
          {relevancePct}% Match
        </div>
      </div>

      <div className="card-body">
        {item.is_unbranded ? (
          <div className="card-brand" style={{ color: "#059669" }}>
            Unbranded Commodity
          </div>
        ) : (
          item.brand && <div className="card-brand">{item.brand}</div>
        )}
        <h3 className="card-title" title={item.product_name}>
          {item.product_name}
        </h3>

        <div className="card-category">{item.category}</div>

        <div className="card-meta-list">
          <div className="meta-row">
            <ShieldCheck size={13} color="#059669" />
            <span>Source:</span> {item.source}
          </div>
          {item.license && (
            <div className="meta-row" title={item.license}>
              <span>License:</span> {item.license.length > 28 ? item.license.substring(0, 28) + "..." : item.license}
            </div>
          )}
          {item.creator && (
            <div className="meta-row" title={item.creator}>
              <User size={13} color="#64748b" />
              <span>By:</span> {item.creator.length > 25 ? item.creator.substring(0, 25) + "..." : item.creator}
            </div>
          )}
        </div>

        <div className="card-actions">
          {item.source_url ? (
            <a
              href={item.source_url}
              target="_blank"
              rel="noopener noreferrer"
              className="btn-secondary"
              title="Open verified provider product page"
            >
              <ExternalLink size={14} />
              <span>Source</span>
            </a>
          ) : (
            <button
              type="button"
              className="btn-secondary"
              onClick={() => onViewDetails(item)}
              title="View metadata"
            >
              <Maximize2 size={14} />
              <span>Details</span>
            </button>
          )}

          <button
            type="button"
            className={`btn-save ${isSaved ? "saved" : ""}`}
            onClick={handleSaveClick}
            disabled={isSaved || saving}
          >
            {isSaved ? (
              <>
                <Check size={14} />
                <span>Saved</span>
              </>
            ) : (
              <>
                <Bookmark size={14} />
                <span>{saving ? "Saving..." : "Save Product"}</span>
              </>
            )}
          </button>
        </div>
      </div>
    </div>
  );
}
