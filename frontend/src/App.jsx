import React, { useState, useEffect } from "react";
import Header from "./components/Header";
import Home from "./pages/Home";
import SavedProducts from "./pages/SavedProducts";
import ProductDetailModal from "./components/ProductDetailModal";
import { getSavedProducts, saveProduct, deleteProduct, checkHealth } from "./services/api";
import { CheckCircle2, AlertCircle, ShoppingBag } from "lucide-react";

export default function App() {
  const [currentTab, setCurrentTab] = useState("search");
  const [savedProducts, setSavedProducts] = useState([]);
  const [selectedDetailItem, setSelectedDetailItem] = useState(null);
  const [toast, setToast] = useState(null);

  const showToast = (message, type = "success") => {
    setToast({ message, type });
    setTimeout(() => {
      setToast(null);
    }, 3500);
  };

  const loadSavedProducts = async () => {
    try {
      const data = await getSavedProducts();
      setSavedProducts(data);
    } catch (err) {
      console.warn("Could not load saved products on mount:", err);
    }
  };

  useEffect(() => {
    loadSavedProducts();
    checkHealth()
      .then((res) => console.log("Backend healthy:", res))
      .catch((err) => console.warn("Backend not yet connected:", err));
  }, []);

  const handleSaveProduct = async (productItem) => {
    try {
      const saved = await saveProduct({
        product_name: productItem.product_name,
        brand: productItem.brand,
        category: productItem.category,
        image_url: productItem.image_url,
        thumbnail_url: productItem.thumbnail_url,
        source: productItem.source,
        source_url: productItem.source_url,
        license: productItem.license,
        creator: productItem.creator,
        match_type: productItem.match_type,
        relevance: productItem.relevance,
      });
      setSavedProducts((prev) => [saved, ...prev]);
      showToast(`Saved "${productItem.product_name}" to catalogue!`, "success");
    } catch (err) {
      console.error("Save product error:", err);
      showToast("Failed to save product to database", "error");
    }
  };

  const handleDeleteProduct = async (productId) => {
    try {
      await deleteProduct(productId);
      setSavedProducts((prev) => prev.filter((p) => p.id !== productId));
      showToast("Product removed from catalogue", "success");
    } catch (err) {
      console.error("Delete product error:", err);
      showToast("Failed to remove product", "error");
    }
  };

  return (
    <div style={{ minHeight: "100vh", display: "flex", flexDirection: "column" }}>
      <Header
        currentTab={currentTab}
        onSelectTab={setCurrentTab}
        savedCount={savedProducts.length}
      />

      <main style={{ flex: 1, paddingBottom: "3rem" }}>
        {currentTab === "search" ? (
          <Home
            savedProducts={savedProducts}
            onSaveProduct={handleSaveProduct}
            onViewDetails={setSelectedDetailItem}
            showToast={showToast}
          />
        ) : (
          <SavedProducts
            savedProducts={savedProducts}
            onDeleteProduct={handleDeleteProduct}
            onViewDetails={setSelectedDetailItem}
            onGoToSearch={() => setCurrentTab("search")}
          />
        )}
      </main>

      <footer
        style={{
          borderTop: "1px solid #e2e8f0",
          background: "#ffffff",
          padding: "1.5rem 0",
          textAlign: "center",
          color: "#64748b",
          fontSize: "0.85rem",
        }}
      >
        <div className="container">
          <div style={{ display: "flex", alignItems: "center", justifyContent: "center", gap: "0.5rem" }}>
            <ShoppingBag size={16} color="#059669" />
            <span>StoreImage Finder — Departmental Store Product Image Search Engine</span>
          </div>
          <p style={{ marginTop: "0.35rem", fontSize: "0.775rem", color: "#94a3b8" }}>
            Real product images retrieved from Open Food Facts, Wikimedia Commons, Open Beauty Facts, Open Products Facts & Openverse.
          </p>
        </div>
      </footer>

      {/* Modal */}
      {selectedDetailItem && (
        <ProductDetailModal
          item={selectedDetailItem}
          onClose={() => setSelectedDetailItem(null)}
        />
      )}

      {/* Toast Notification */}
      {toast && (
        <div className="toast">
          {toast.type === "error" ? (
            <AlertCircle size={18} color="#ef4444" />
          ) : (
            <CheckCircle2 size={18} color="#10b981" />
          )}
          <span>{toast.message}</span>
        </div>
      )}
    </div>
  );
}
