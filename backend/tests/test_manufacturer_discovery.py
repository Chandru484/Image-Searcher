"""Stage 3.67 — manufacturer discovery unit tests (mocked, no network)."""
import json

import pytest
import requests

from app.services.manufacturer_discovery import (
    extract_page_images,
    discover_shopify,
    discover_source,
)


# ------------------------------------------------------------ html extract

SAMPLE_HTML = """
<html><head>
<title>Test Product Page</title>
<meta property="og:image" content="https://cdn.example.com/og-pack.png">
<script type="application/ld+json">
{"@type":"Product","image":["https://cdn.example.com/ld1.jpg","https://cdn.example.com/ld2.png"]}
</script>
</head><body>
<img src="/assets/img/logo-icon.png" alt="logo">
<img src="https://cdn.example.com/products/widget-500g.webp" alt="Widget 500g" class="prod-img">
<img src="data:image/png;base64,AAAA" alt="skip">
<script>var cfg={"hero":"https://cdn.example.com\\/banners\\/hero-shot.jpg"};</script>
</body></html>
"""


def test_extract_og_jsonld_and_img():
    cands = extract_page_images(SAMPLE_HTML, "https://shop.example.com/p/1",
                                respect_robots=False)
    urls = {c["url"] for c in cands}
    assert "https://cdn.example.com/og-pack.png" in urls
    assert "https://cdn.example.com/ld1.jpg" in urls
    assert "https://cdn.example.com/products/widget-500g.webp" in urls


def test_extract_js_blob_fallback_for_sparse_pages():
    """JS-embedded CDN URLs are found when the page has few <img> tags
    (Next.js/AEM-style sites like britannia.co.in)."""
    html = ('<html><body><script>var d="https:\\/\\/cdn.example.com\\/'
            'packs\\/widget-packshot.png";</script></body></html>')
    cands = extract_page_images(html, "https://shop.example.com/p",
                                respect_robots=False)
    assert any(c["url"] == "https://cdn.example.com/packs/widget-packshot.png"
               for c in cands)


def test_extract_skips_ui_assets_and_data_uris():
    cands = extract_page_images(SAMPLE_HTML, "https://shop.example.com/p/1",
                                respect_robots=False)
    urls = {c["url"] for c in cands}
    assert not any("logo-icon" in u for u in urls)
    assert not any(u.startswith("data:") for u in urls)


def test_extract_relative_urls_absolutized():
    html = '<html><body><img src="/img/pic.png"></body></html>'
    cands = extract_page_images(html, "https://shop.example.com/cat",
                                respect_robots=False)
    assert cands[0]["url"] == "https://shop.example.com/img/pic.png"


# ------------------------------------------------------------- shopify

class _FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    @property
    def text(self):
        return json.dumps(self._payload)


class _FakeSession:
    def __init__(self, pages):
        self._pages = list(pages)
        self.calls = []

    def get(self, url, **kw):
        self.calls.append(url)
        if not self._pages:
            return _FakeResp({"products": []})
        return _FakeResp({"products": self._pages.pop(0)})


def _product(title, handle, variants, images):
    return {"title": title, "handle": handle,
            "variants": [{"title": v} for v in variants],
            "images": [{"src": s} for s in images]}


def test_shopify_discovery_variant_images_and_sizes(monkeypatch):
    monkeypatch.setattr(
        "app.services.manufacturer_discovery.robots_allows", lambda u: True)
    session = _FakeSession([[
        _product("Chilli Powder", "chilli-powder", ["100g", "500g"],
                 ["https://cdn.shopify.com/f/chilli-100g.webp",
                  "https://cdn.shopify.com/f/chilli-500g.webp"]),
    ]])
    src = {"company": "TestMfr", "domain": "test.example.com",
           "kind": "shopify_json",
           "products_endpoint": "https://test.example.com/products.json",
           "page_size": 50, "max_pages": 5}
    out = discover_shopify(src, session=session, delay=0)
    assert len(out) == 2
    assert all(r["provenance"] == "manufacturer_official" for r in out)
    assert out[0]["variant_sizes"] == ["100g", "500g"]
    assert out[0]["source_url"] == "https://test.example.com/products/chilli-powder"
    # single page: page_size 50 > 1 product -> stops after first page
    assert len(session.calls) == 1


def test_shopify_pagination(monkeypatch):
    monkeypatch.setattr(
        "app.services.manufacturer_discovery.robots_allows", lambda u: True)
    full = [_product(f"P{i}", f"p{i}", ["100g"], [f"https://x/{i}.png"])
            for i in range(50)]
    session = _FakeSession([full, [_product("Last", "last", ["1kg"], ["https://x/l.png"])]])
    src = {"company": "T", "domain": "t.example.com", "kind": "shopify_json",
           "products_endpoint": "https://t.example.com/products.json",
           "page_size": 50, "max_pages": 5}
    out = discover_shopify(src, session=session, delay=0)
    assert len(session.calls) == 2
    assert len(out) == 51


def test_discover_source_unknown_kind_returns_empty():
    assert discover_source({"kind": "bogus", "domain": "x"}) == []


def test_discover_source_never_raises():
    class _BadSession:
        def get(self, *a, **k):
            raise RuntimeError("boom")
    out = discover_source(
        {"kind": "html_scan", "company": "X", "domain": "x.com",
         "pages": ["https://x.com/p"]}, session=_BadSession(), delay=0)
    assert out == []
