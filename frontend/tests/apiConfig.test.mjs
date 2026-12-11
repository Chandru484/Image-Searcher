import { test } from "node:test";
import assert from "node:assert/strict";
import { resolveApiBase, DEFAULT_API_BASE } from "../src/services/apiConfig.js";

test("defaults to local backend when env is missing", () => {
  assert.equal(resolveApiBase(undefined), DEFAULT_API_BASE);
  assert.equal(resolveApiBase({}), DEFAULT_API_BASE);
});

test("defaults to local backend when VITE_API_BASE is empty or blank", () => {
  assert.equal(resolveApiBase({ VITE_API_BASE: "" }), DEFAULT_API_BASE);
  assert.equal(resolveApiBase({ VITE_API_BASE: "   " }), DEFAULT_API_BASE);
});

test("uses VITE_API_BASE when provided", () => {
  assert.equal(
    resolveApiBase({ VITE_API_BASE: "https://storeimage-finder-api.onrender.com" }),
    "https://storeimage-finder-api.onrender.com"
  );
});

test("strips trailing slashes", () => {
  assert.equal(
    resolveApiBase({ VITE_API_BASE: "https://api.example.com/" }),
    "https://api.example.com"
  );
  assert.equal(
    resolveApiBase({ VITE_API_BASE: "https://api.example.com///" }),
    "https://api.example.com"
  );
});

test("ignores non-string values", () => {
  assert.equal(resolveApiBase({ VITE_API_BASE: 42 }), DEFAULT_API_BASE);
  assert.equal(resolveApiBase({ VITE_API_BASE: null }), DEFAULT_API_BASE);
});
