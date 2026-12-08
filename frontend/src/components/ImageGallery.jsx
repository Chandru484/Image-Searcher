import React from "react";
import ImageCard from "./ImageCard";
import { Info, Languages } from "lucide-react";

export default function ImageGallery({
  results,
  query,
  originalQuery,
  detectedLanguage,
  translatedQuery,
  category,
  savedProductIds,
  onSaveProduct,
  onViewDetails,
}) {
  if (!results || results.length === 0) {
    return null;
  }

  const isFewerThanRequested = results.length < 5;
  const wasTranslated = detectedLanguage && detectedLanguage !== "english" && originalQuery !== query;

  return (
    <div style={{ marginTop: "1rem" }}>
      {/* Translation Notice Banner */}
      {wasTranslated && (
        <div
          style={{
            background: "#eff6ff",
            border: "1px solid #bfdbfe",
            color: "#1e40af",
            padding: "0.65rem 1rem",
            borderRadius: "0.5rem",
            fontSize: "0.875rem",
            marginBottom: "1rem",
            display: "flex",
            alignItems: "center",
            gap: "0.5rem",
          }}
        >
          <Languages size={18} />
          <span>
            Detected <strong>{detectedLanguage.toUpperCase()}</strong>: Automatically translated{" "}
            <span style={{ textDecoration: "underline" }}>"{originalQuery}"</span> &rarr;{" "}
            <strong>"{query}"</strong> to query global product repositories.
          </span>
        </div>
      )}

      <div className="results-info-bar">
        <div>
          Showing <strong>{results.length}</strong> genuine result{results.length !== 1 ? "s" : ""} for{" "}
          <span className="query-tag">"{query}"</span> in <em>{category}</em>
        </div>
      </div>

      {isFewerThanRequested && (
        <div
          style={{
            background: "#f0fdf4",
            border: "1px solid #bbf7d0",
            color: "#166534",
            padding: "0.75rem 1rem",
            borderRadius: "0.5rem",
            fontSize: "0.85rem",
            marginBottom: "1.25rem",
            display: "flex",
            alignItems: "center",
            gap: "0.5rem",
          }}
        >
          <Info size={16} />
          <span>
            Only verified genuine matches were retained ({results.length} found). No unrelated filler images were added.
          </span>
        </div>
      )}

      <div className="image-grid image-grid-5">
        {results.map((item, index) => {
          const isSaved = savedProductIds.has(item.image_url);
          return (
            <ImageCard
              key={`${item.image_url}-${index}`}
              item={item}
              isSaved={isSaved}
              onSave={onSaveProduct}
              onViewDetails={onViewDetails}
            />
          );
        })}
      </div>
    </div>
  );
}
