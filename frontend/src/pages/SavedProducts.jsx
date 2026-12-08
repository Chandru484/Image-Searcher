import React, { useState } from "react";
import {
  BookmarkCheck,
  Search,
  Trash2,
  ExternalLink,
  ShieldCheck,
  Calendar,
  Layers,
  ImageOff,
  Maximize2,
} from "lucide-react";

export default function SavedProducts({
  savedProducts,
  onDeleteProduct,
  onViewDetails,
  onGoToSearch,
}) {
  const [filterQuery, setFilterQuery] = useState("");
  const [selectedCat, setSelectedCat] = useState("all");
  const [imgErrors, setImgErrors] = useState({});

  const handleImgError = (id) => {
    setImgErrors((prev) => ({ ...prev, [id]: true }));
  };

  // Filter saved products by category and query
  const filteredProducts = savedProducts.filter((item) => {
    const matchesCat =
      selectedCat === "all" ||
      item.category.toLowerCase().replace(/ /g, "_") === selectedCat.toLowerCase().replace(/ /g, "_") ||
      item.category.toLowerCase() === selectedCat.toLowerCase();

    const matchesQuery =
      !filterQuery.trim() ||
      item.product_name.toLowerCase().includes(filterQuery.toLowerCase()) ||
      (item.brand && item.brand.toLowerCase().includes(filterQuery.toLowerCase())) ||
      item.category.toLowerCase().includes(filterQuery.toLowerCase());

    return matchesCat && matchesQuery;
  });

  return (
    <div className="container" style={{ padding: "2rem 1rem" }}>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          flexWrap: "wrap",
          gap: "1rem",
          marginBottom: "1.5rem",
        }}
      >
        <div>
          <h1 style={{ fontSize: "1.75rem", fontWeight: 800, color: "#0f172a" }}>
            Saved Product Catalogue
          </h1>
          <p style={{ color: "#64748b", fontSize: "0.95rem" }}>
            {savedProducts.length} saved product image{savedProducts.length !== 1 ? "s" : ""} in local SQLite catalogue
          </p>
        </div>

        {savedProducts.length > 0 && (
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                background: "#ffffff",
                border: "1px solid #e2e8f0",
                borderRadius: "0.5rem",
                padding: "0.4rem 0.75rem",
              }}
            >
              <Search size={16} color="#94a3b8" style={{ marginRight: "0.5rem" }} />
              <input
                type="text"
                placeholder="Filter saved items..."
                value={filterQuery}
                onChange={(e) => setFilterQuery(e.target.value)}
                style={{
                  border: "none",
                  outline: "none",
                  fontSize: "0.875rem",
                  width: "160px",
                }}
              />
            </div>
          </div>
        )}
      </div>

      {savedProducts.length === 0 ? (
        <div className="empty-box">
          <BookmarkCheck className="empty-icon" />
          <h3 className="empty-title">Your Catalogue is Empty</h3>
          <p className="empty-desc">
            Search for departmental store products and click <strong>"Save Product"</strong> to add genuine images to your catalogue.
          </p>
          <button
            type="button"
            className="search-btn"
            style={{ margin: "1.5rem auto 0" }}
            onClick={onGoToSearch}
          >
            Start Searching
          </button>
        </div>
      ) : filteredProducts.length === 0 ? (
        <div className="empty-box">
          <Search className="empty-icon" />
          <h3 className="empty-title">No Saved Items Matched</h3>
          <p className="empty-desc">
            No products in your saved catalogue match "<strong>{filterQuery}</strong>".
          </p>
        </div>
      ) : (
        <div className="image-grid image-grid-5">
          {filteredProducts.map((item) => {
            const hasErr = imgErrors[item.id];
            const dateStr = item.created_at
              ? new Date(item.created_at).toLocaleDateString(undefined, {
                  year: "numeric",
                  month: "short",
                  day: "numeric",
                })
              : null;

            return (
              <div key={item.id} className="product-card">
                <div className="card-image-wrap">
                  {!hasErr ? (
                    <img
                      src={item.local_image_path ? `/static/images/${item.id}.jpg` : (item.thumbnail_url || item.image_url)}
                      alt={item.product_name}
                      className="product-img"
                      loading="lazy"
                      onError={() => handleImgError(item.id)}
                      onClick={() => onViewDetails(item)}
                      style={{ cursor: "pointer" }}
                    />
                  ) : (
                    <div className="image-fallback">
                      <ImageOff size={32} />
                      <span>Image unavailable</span>
                    </div>
                  )}

                  <div className="relevance-pill" style={{ left: "0.65rem", right: "auto", fontSize: "0.7rem" }}>
                    ID #{item.id}
                  </div>
                </div>

                <div className="card-body">
                  {item.brand && <div className="card-brand">{item.brand}</div>}
                  <h3 className="card-title" title={item.product_name}>
                    {item.product_name}
                  </h3>

                  <div className="card-category">{item.category}</div>

                  <div className="card-meta-list">
                    <div className="meta-row">
                      <ShieldCheck size={13} color="#059669" />
                      <span>Source:</span> {item.source}
                    </div>
                    {dateStr && (
                      <div className="meta-row">
                        <Calendar size={13} color="#64748b" />
                        <span>Saved:</span> {dateStr}
                      </div>
                    )}
                    {item.license && (
                      <div className="meta-row" title={item.license}>
                        <span>License:</span> {item.license.length > 25 ? item.license.substring(0, 25) + "..." : item.license}
                      </div>
                    )}
                  </div>

                  <div className="card-actions">
                    <button
                      type="button"
                      className="btn-secondary"
                      onClick={() => onViewDetails(item)}
                      title="View details"
                    >
                      <Maximize2 size={14} />
                      <span>View</span>
                    </button>

                    {item.source_url && (
                      <a
                        href={item.source_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="btn-secondary"
                        title="Source link"
                      >
                        <ExternalLink size={14} />
                      </a>
                    )}

                    <button
                      type="button"
                      className="btn-secondary"
                      style={{ color: "#ef4444", borderColor: "#fecaca" }}
                      onClick={() => onDeleteProduct(item.id)}
                      title="Remove from catalogue"
                    >
                      <Trash2 size={14} />
                      <span>Remove</span>
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
