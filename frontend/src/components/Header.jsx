import React from "react";
import { ShoppingBag, Search, BookmarkCheck } from "lucide-react";

export default function Header({ currentTab, onSelectTab, savedCount }) {
  return (
    <header className="app-header">
      <div className="container">
        <div className="header-inner">
          <div
            className="brand-logo"
            style={{ cursor: "pointer" }}
            onClick={() => onSelectTab("search")}
          >
            <div className="brand-icon">
              <ShoppingBag size={22} />
            </div>
            <div>
              <span>StoreImage</span>{" "}
              <span style={{ color: "var(--primary)" }}>Finder</span>
            </div>
          </div>

          <nav className="nav-links">
            <button
              className={`nav-btn ${currentTab === "search" ? "active" : ""}`}
              onClick={() => onSelectTab("search")}
            >
              <Search size={16} />
              <span>Search Engine</span>
            </button>

            <button
              className={`nav-btn ${currentTab === "saved" ? "active" : ""}`}
              onClick={() => onSelectTab("saved")}
            >
              <BookmarkCheck size={16} />
              <span>Saved Catalogue</span>
              {savedCount > 0 && (
                <span className="badge-count">{savedCount}</span>
              )}
            </button>
          </nav>
        </div>
      </div>
    </header>
  );
}
