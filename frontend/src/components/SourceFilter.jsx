import React from "react";
import { Layers, Search, Apple, Sparkles, Home, Coffee } from "lucide-react";

const SOURCE_ITEMS = [
  { id: "all", label: "All Sources", icon: Layers },
  { id: "Tavily Images", label: "Tavily Images", icon: Search },
  { id: "Open Food Facts", label: "Open Food Facts", icon: Apple },
  { id: "Open Beauty Facts", label: "Open Beauty Facts", icon: Sparkles },
  { id: "Open Products Facts", label: "Open Products Facts", icon: Home },
  { id: "Wikimedia Commons", label: "Wikimedia Commons", icon: Coffee },
  { id: "Openverse", label: "Openverse", icon: Layers },
  { id: "DDGS Images", label: "DDGS Images", icon: Search },
];

export default function SourceFilter({ selectedSource, onSelectSource }) {
  return (
    <div className="source-filter-wrap">
      <div className="source-filter-label">Filter by image source:</div>
      <div className="category-filter-bar">
        {SOURCE_ITEMS.map((item) => {
          const IconComponent = item.icon;
          const isActive = selectedSource === item.id;
          return (
            <button
              key={item.id}
              type="button"
              className={`cat-btn ${isActive ? "active" : ""}`}
              onClick={() => onSelectSource(item.id)}
            >
              <IconComponent size={15} />
              <span>{item.label}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
