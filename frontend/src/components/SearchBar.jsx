import React from "react";
import { Search, X, Loader2, Languages, ShieldCheck, Tag } from "lucide-react";

const EXAMPLE_QUERIES = [
  { label: "Aavin Milk", query: "Aavin Milk", unbranded: false },
  { label: "Aachi Sambar Powder", query: "Aachi Sambar Powder", unbranded: false },
  { label: "Idhayam Oil", query: "Idhayam Sesame Oil", unbranded: false },
  { label: "Hamam Soap", query: "Hamam Soap", unbranded: false },
  { label: "முருங்கைக்காய் (Drumstick)", query: "முருங்கைக்காய்", unbranded: true },
  { label: "Ponni Rice", query: "Ponni Rice", unbranded: true },
  { label: "chinna vengayam (Shallots)", query: "chinna vengayam", unbranded: true },
  { label: "தக்காளி (Tomato)", query: "தக்காளி", unbranded: true },
  { label: "Tata Salt", query: "Tata Salt", unbranded: false },
  { label: "Milk Bikis", query: "Milk Bikis", unbranded: false },
];

export default function SearchBar({
  query,
  setQuery,
  onSearch,
  isLoading,
  onSelectExample,
  unbrandedOnly,
  onToggleUnbranded,
}) {
  const handleSubmit = (e) => {
    e.preventDefault();
    if (query.trim() && !isLoading) {
      onSearch(query);
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === "Enter") {
      handleSubmit(e);
    }
  };

  return (
    <div className="search-container">
      <form onSubmit={handleSubmit}>
        <div className="search-box">
          <Search size={20} color="#94a3b8" style={{ marginRight: "0.5rem" }} />
          <input
            type="text"
            className="search-input"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Search in English, Tamil (தக்காளி), or Tanglish (thakkali, Tata uppu)..."
            autoFocus
          />
          {query && !isLoading && (
            <button
              type="button"
              className="clear-btn"
              onClick={() => setQuery("")}
              title="Clear search"
            >
              <X size={16} />
            </button>
          )}
          <button
            type="submit"
            className="search-btn"
            disabled={!query.trim() || isLoading}
          >
            {isLoading ? (
              <>
                <Loader2 size={16} className="animate-spin" />
                <span>Searching...</span>
              </>
            ) : (
              <span>Find Images</span>
            )}
          </button>
        </div>
      </form>

      {/* Unbranded Mode Toggle Bar */}
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem", marginTop: "0.75rem" }}>
        <button
          type="button"
          className={`unbranded-toggle-btn ${unbrandedOnly ? "active" : ""}`}
          onClick={() => onToggleUnbranded(!unbrandedOnly)}
          title="When enabled, returns pure authentic commodity photographs without commercial brand logos or packaging"
        >
          <ShieldCheck size={16} />
          <span>
            {unbrandedOnly
              ? "✓ Unbranded Mode Active (No Brand Names/Logos)"
              : "📷 Prefer Unbranded / No Brand Name"}
          </span>
        </button>

        <span style={{ fontSize: "0.8rem", color: "#64748b" }}>
          {unbrandedOnly ? "Searching Wikimedia Commons & Openverse" : "Searching all 5 open repositories"}
        </span>
      </div>

      <div className="chips-container" style={{ marginTop: "1rem" }}>
        <span className="chips-label">
          <Languages size={14} style={{ display: "inline", verticalAlign: "middle", marginRight: "0.25rem" }} />
          Quick Searches:
        </span>
        {EXAMPLE_QUERIES.map((example) => (
          <button
            key={example.label}
            type="button"
            className="chip"
            onClick={() => onSelectExample(example.query, example.unbranded)}
          >
            {example.label}
          </button>
        ))}
      </div>
    </div>
  );
}
