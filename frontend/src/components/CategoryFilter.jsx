import React from "react";
import {
  Layers,
  ShoppingBag,
  Apple,
  Sparkles,
  Home,
  Coffee,
  Baby,
  Snowflake,
  MoreHorizontal,
} from "lucide-react";

const CATEGORY_ITEMS = [
  { id: "all", label: "All Categories", icon: Layers },
  { id: "packaged_groceries", label: "Packaged Groceries", icon: ShoppingBag },
  { id: "fruits_and_vegetables", label: "Fruits & Vegetables", icon: Apple },
  { id: "personal_care", label: "Personal Care", icon: Sparkles },
  { id: "baby_care", label: "Baby Care", icon: Baby },
  { id: "household_products", label: "Household Products", icon: Home },
  { id: "beverages_and_snacks", label: "Beverages & Snacks", icon: Coffee },
  { id: "frozen_and_ready_to_eat", label: "Frozen & RTE", icon: Snowflake },
  { id: "other", label: "Other", icon: MoreHorizontal },
];

export default function CategoryFilter({ selectedCategory, onSelectCategory }) {
  return (
    <div className="category-filter-bar">
      {CATEGORY_ITEMS.map((item) => {
        const IconComponent = item.icon;
        const isActive = selectedCategory === item.id;
        return (
          <button
            key={item.id}
            type="button"
            className={`cat-btn ${isActive ? "active" : ""}`}
            onClick={() => onSelectCategory(item.id)}
          >
            <IconComponent size={15} />
            <span>{item.label}</span>
          </button>
        );
      })}
    </div>
  );
}
