import axios from "axios";
import { resolveApiBase } from "./apiConfig";

// Backend base URL: VITE_API_BASE at build time, else local dev backend.
export const API_BASE = resolveApiBase(import.meta.env);

// Route remote images through the backend so sites that block hotlinking still show.
export const proxiedImageUrl = (url) => {
  if (!url) return "";
  return `${API_BASE}/api/images/proxy?url=${encodeURIComponent(url)}`;
};

export const searchImages = async (query, category = "all", limit = 5, unbranded = false, source = "all") => {
  const params = {
    q: query.trim(),
    limit: limit,
  };
  if (category && category !== "all") {
    params.category = category;
  }
  if (unbranded) {
    params.unbranded = true;
  }
  if (source && source !== "all") {
    params.source = source;
  }
  const response = await axios.get(`${API_BASE}/api/search`, { params });
  return response.data;
};

export const getCategories = async () => {
  const response = await axios.get(`${API_BASE}/api/categories`);
  return response.data;
};

export const saveProduct = async (productData) => {
  const response = await axios.post(`${API_BASE}/api/products/save`, productData);
  return response.data;
};

export const getSavedProducts = async (category = "all") => {
  const params = {};
  if (category && category !== "all") {
    params.category = category;
  }
  const response = await axios.get(`${API_BASE}/api/products/saved`, { params });
  return response.data;
};

export const deleteProduct = async (id) => {
  const response = await axios.delete(`${API_BASE}/api/products/${id}`);
  return response.data;
};

export const checkHealth = async () => {
  const response = await axios.get(`${API_BASE}/health`);
  return response.data;
};
