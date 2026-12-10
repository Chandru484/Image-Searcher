import React, { useState } from "react";
import SearchBar from "../components/SearchBar";
import CategoryFilter from "../components/CategoryFilter";
import SourceFilter from "../components/SourceFilter";
import ImageGallery from "../components/ImageGallery";
import { searchImages } from "../services/api";
import { AlertCircle, ShoppingBag, Search } from "lucide-react";

export default function Home({
  savedProducts,
  onSaveProduct,
  onViewDetails,
  showToast,
}) {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("all");
  const [unbrandedOnly, setUnbrandedOnly] = useState(false);
  const [source, setSource] = useState("all");
  const [isLoading, setIsLoading] = useState(false);
  const [searchResponse, setSearchResponse] = useState(null);
  const [error, setError] = useState(null);

  // Set of saved image URLs for quick lookup
  const savedImageUrls = new Set(savedProducts.map((p) => p.image_url));

  const executeSearch = async (
    searchQuery,
    categoryFilter = category,
    unbranded = unbrandedOnly,
    sourceFilter = source
  ) => {
    const trimmed = searchQuery.trim();
    if (!trimmed) return;

    setIsLoading(true);
    setError(null);

    try {
      const data = await searchImages(trimmed, categoryFilter, 5, unbranded, sourceFilter);
      setSearchResponse(data);
    } catch (err) {
      console.error("Search error:", err);
      let msg = "Could not retrieve product images. Please verify your connection or try again.";

      if (err.code === "ERR_NETWORK" || err.message?.includes("Network Error") || !err.response) {
        msg = "Backend API is not running on port 8001. Start it in PowerShell with: python run_backend.py";
      } else if (err.response?.status === 404) {
        msg = "Backend server returned 404. Ensure StoreImage Finder is running on http://127.0.0.1:8001.";
      } else if (err.response?.data?.detail) {
        msg = err.response.data.detail;
      }

      setError(msg);
      showToast(msg, "error");
    } finally {
      setIsLoading(false);
    }
  };

  const handleCategorySelect = (newCategory) => {
    setCategory(newCategory);
    if (query.trim()) {
      executeSearch(query, newCategory, unbrandedOnly);
    }
  };

  const handleToggleUnbranded = (newUnbranded) => {
    setUnbrandedOnly(newUnbranded);
    if (query.trim()) {
      executeSearch(query, category, newUnbranded, source);
    }
  };

  const handleSourceSelect = (newSource) => {
    setSource(newSource);
    if (query.trim()) {
      executeSearch(query, category, unbrandedOnly, newSource);
    }
  };

  const handleExampleSelect = (exampleQuery, exampleUnbranded = false) => {
    setQuery(exampleQuery);
    setCategory("all");
    setUnbrandedOnly(exampleUnbranded);
    executeSearch(exampleQuery, "all", exampleUnbranded);
  };

  return (
    <div>
      <section className="hero-section">
        <h1 className="hero-title">
          Genuine Store <span>Product Images</span>
        </h1>
        <p className="hero-subtitle">
          Search in <strong>English</strong>, <strong>Tamil</strong> (e.g. தக்காளி, ஆப்பிள்), or <strong>Tanglish</strong> (e.g. thakkali, Tata uppu, vengayam).
          Find authentic branded packaged products or pure unbranded commodity photographs.
        </p>

        <SearchBar
          query={query}
          setQuery={setQuery}
          onSearch={(q) => executeSearch(q, category, unbrandedOnly)}
          isLoading={isLoading}
          onSelectExample={handleExampleSelect}
          unbrandedOnly={unbrandedOnly}
          onToggleUnbranded={handleToggleUnbranded}
        />
      </section>

      <div className="container">
        <CategoryFilter
          selectedCategory={category}
          onSelectCategory={handleCategorySelect}
        />

        <SourceFilter
          selectedSource={source}
          onSelectSource={handleSourceSelect}
        />

        {/* Unbranded Mode Active Banner */}
        {unbrandedOnly && (
          <div className="unbranded-active-banner">
            <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
              <span>📷</span>
              <span>
                <strong>Unbranded Mode Active:</strong> Showing authentic commodity and product photographs without commercial brand logos or packaging.
              </span>
            </div>
            <button
              type="button"
              className="btn-secondary"
              style={{ padding: "0.25rem 0.6rem", fontSize: "0.75rem", background: "#ffffff" }}
              onClick={() => handleToggleUnbranded(false)}
            >
              Show All Images
            </button>
          </div>
        )}

        {/* Error Alert */}
        {error && (
          <div
            style={{
              background: "#fef2f2",
              border: "1px solid #fecaca",
              color: "#991b1b",
              padding: "1rem",
              borderRadius: "0.75rem",
              marginBottom: "1.5rem",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "1rem",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
              <AlertCircle size={20} style={{ flexShrink: 0 }} />
              <span style={{ fontSize: "0.9rem" }}>{error}</span>
            </div>
            <button
              type="button"
              className="btn-secondary"
              style={{ padding: "0.35rem 0.75rem", fontSize: "0.8rem", flexShrink: 0 }}
              onClick={() => executeSearch(query, category)}
            >
              Retry
            </button>
          </div>
        )}

        {/* Loading State Skeleton */}
        {isLoading && (
          <div className="image-grid image-grid-5">
            {[1, 2, 3, 4, 5].map((n) => (
              <div key={n} className="skeleton-card">
                <div className="skeleton-image" />
                <div className="skeleton-body">
                  <div className="skeleton-line" style={{ width: "40%" }} />
                  <div className="skeleton-line" style={{ width: "85%" }} />
                  <div className="skeleton-line" style={{ width: "60%" }} />
                  <div className="skeleton-line" style={{ width: "50%", marginTop: "auto" }} />
                </div>
              </div>
            ))}
          </div>
        )}

        {/* Search Results */}
        {!isLoading && searchResponse && searchResponse.results.length > 0 && (
          <ImageGallery
            results={searchResponse.results}
            query={searchResponse.query}
            originalQuery={searchResponse.original_query}
            detectedLanguage={searchResponse.detected_language}
            translatedQuery={searchResponse.translated_query}
            category={searchResponse.category}
            savedProductIds={savedImageUrls}
            onSaveProduct={onSaveProduct}
            onViewDetails={onViewDetails}
          />
        )}

        {/* No Results Found State */}
        {!isLoading && searchResponse && searchResponse.results.length === 0 && (
          <div className="empty-box">
            <Search className="empty-icon" />
            <h3 className="empty-title">No Genuine Images Found</h3>
            <p className="empty-desc">
              We couldn't find verified product images for <strong>"{searchResponse.original_query || searchResponse.query}"</strong> in the open repositories.
              Try searching with the brand name or alternate spellings (e.g. "Tata Salt", "Apple", "Dove Soap").
            </p>
          </div>
        )}

        {/* Initial Empty State Before Any Search */}
        {!isLoading && !searchResponse && (
          <div className="empty-box">
            <ShoppingBag className="empty-icon" />
            <h3 className="empty-title">Ready to Search Products</h3>
            <p className="empty-desc">
              Enter any grocery or produce term in <strong>English</strong>, <strong>Tamil</strong>, or <strong>Tanglish</strong> above, or click one of the quick suggestions!
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
