"""Stage 3.76 — Brand-site provider tests (config registry, JSON-LD/og:image, robots.txt, feature flag)."""
import json

import httpx
import pytest

from app.providers.brand_site import (
    BrandSiteImageProvider,
    brand_site_configured,
    extract_product_images_from_html,
)
from app.services.query_processor import process_query


def test_brand_site_disabled_by_default(monkeypatch):
    monkeypatch.delenv("BRAND_SITE_ENABLED", raising=False)
    assert brand_site_configured() is False


def test_extract_json_ld_and_og_image():
    html = """
    <html>
      <head>
        <title>Aachi Chilli Powder 100g</title>
        <meta property="og:image" content="/cdn/aachi-og.jpg" />
        <script type="application/ld+json">
          {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": "Aachi Chilli Powder 100g Pack",
            "image": ["https://aachifoods.com/cdn/chilli-100g.jpg"]
          }
        </script>
      </head>
    </html>
    """
    items = extract_product_images_from_html(html, "https://aachifoods.com/products/chilli", "Aachi")
    urls = [x["image_url"] for x in items]
    assert "https://aachifoods.com/cdn/chilli-100g.jpg" in urls
    assert "https://aachifoods.com/cdn/aachi-og.jpg" in urls
    assert items[0]["product_name"] == "Aachi Chilli Powder 100g Pack"
    assert items[0]["brand"] == "Aachi"
    assert items[0]["source"] == "Brand Site"


@pytest.mark.asyncio
async def test_brand_site_respects_robots_txt_and_caches(tmp_path, monkeypatch):
    monkeypatch.setenv("BRAND_SITE_ENABLED", "true")
    reg = tmp_path / "brand_sites.json"
    reg.write_text(json.dumps({
        "brands": {
            "aachi": {
                "canonical_brand": "Aachi",
                "domains": ["aachifoods.com"],
                "seed_urls": [
                    "https://aachifoods.com/private/hidden",
                    "https://aachifoods.com/collections/masalas",
                ],
            }
        }
    }), encoding="utf-8")

    page_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal page_calls
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")
        if request.url.path == "/collections/masalas":
            page_calls += 1
            return httpx.Response(
                200,
                text='<meta property="og:title" content="Aachi Chilli Powder"><meta property="og:image" content="https://aachifoods.com/chilli.jpg">',
            )
        return httpx.Response(404)

    provider = BrandSiteImageProvider(registry_path=reg)
    provider._min_interval = 0.0
    qi = process_query("Aachi Chilli Powder")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res1 = await provider.search(client, "Aachi Chilli Powder", qi, limit=5)
        res2 = await provider.search(client, "Aachi Chilli Powder", qi, limit=5)

    assert len(res1) == 1
    assert res1[0]["image_url"] == "https://aachifoods.com/chilli.jpg"
    assert len(res2) == 1
    assert page_calls == 1  # second call served from in-memory page cache
