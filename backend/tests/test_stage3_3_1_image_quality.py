"""Stage 3.3.1 — D2: valid product images must not be discarded just because
their background is not white.

Root cause fixed in ``app.services.image_validator.score_image_quality``: a valid
image whose border was not white scored exactly ``0.0``, the same sentinel used
for dead/unusable images. Downstream filters (``app.api.search._drop_dead_images``
and the quality filter in ``app.services.image_search.search``) treat
``0.0`` as a dead link, so valid coloured/lifestyle product photos were dropped.

The fix keeps ``0.0`` reserved for dead or unusable images and returns a small
positive score for a valid non-white image. Broken images, wrong content types
and unsupported sizes are still rejected. Background quality and product
relevance stay separate.
"""

import io

import pytest
from PIL import Image

import app.api.search as search_api
import app.services.image_search as image_search_mod
import app.services.image_validator as image_validator
from app.services.image_search import ImageSearchService, WHITE_BACKGROUND_MIN
from app.services.image_search_manager import ImageSearchManager
from app.services.image_validator import (
    check_image_url_online,
    score_image_quality,
    MAX_IMAGE_SIZE_BYTES,
)
from app.services.image_ranker import calculate_relevance
from app.services.query_processor import process_query
from app.thresholds import MIN_RELEVANCE_THRESHOLD


# --------------------------------------------------------------------- helpers

class _FakeResponse:
    def __init__(self, status_code=200, content=b"", headers=None):
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}


class _FakeGetClient:
    """Minimal httpx.AsyncClient stand-in exposing only ``.get``."""

    def __init__(self, response):
        self._response = response

    async def get(self, url, headers=None, timeout=None, follow_redirects=True):
        return self._response


def _png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _white_bg_image() -> Image.Image:
    """Product photo on a clean white background (border all white)."""
    image = Image.new("RGB", (400, 400), (255, 255, 255))
    for x in range(150, 250):
        for y in range(150, 250):
            image.putpixel((x, y), (200, 30, 30))
    return image


def _colored_bg_image() -> Image.Image:
    """Product photo on a solid coloured background (border not white)."""
    return Image.new("RGB", (400, 400), (30, 60, 200))


def _lifestyle_bg_image() -> Image.Image:
    """Product photo with a lifestyle/shelf-tone background (border not white)."""
    return Image.new("RGB", (400, 400), (120, 90, 60))


def _image_response(image: Image.Image) -> _FakeResponse:
    return _FakeResponse(
        status_code=200,
        content=_png_bytes(image),
        headers={"content-type": "image/png"},
    )


@pytest.fixture
def allow_domains(monkeypatch):
    """Skip DNS/SSRF resolution so the pixel-scoring logic is tested offline."""
    monkeypatch.setattr(image_validator, "is_allowed_domain", lambda url: True)


# ------------------------------------------------------- score_image_quality

@pytest.mark.asyncio
async def test_valid_white_background_scores_high(allow_domains):
    score = await score_image_quality(
        _FakeGetClient(_image_response(_white_bg_image())),
        "https://example.com/white.png",
    )
    assert score is not None
    assert score >= WHITE_BACKGROUND_MIN


@pytest.mark.asyncio
async def test_valid_colored_background_is_not_dead(allow_domains):
    """D2 regression: a valid non-white image must not score the dead sentinel."""
    score = await score_image_quality(
        _FakeGetClient(_image_response(_colored_bg_image())),
        "https://example.com/colored.png",
    )
    assert score is not None
    assert score > 0.0
    assert score < WHITE_BACKGROUND_MIN


@pytest.mark.asyncio
async def test_valid_lifestyle_background_is_not_dead(allow_domains):
    score = await score_image_quality(
        _FakeGetClient(_image_response(_lifestyle_bg_image())),
        "https://example.com/lifestyle.png",
    )
    assert score is not None
    assert score > 0.0
    assert score < WHITE_BACKGROUND_MIN


@pytest.mark.asyncio
async def test_low_background_score_valid_content_is_not_zero(allow_domains):
    """A low background score with valid image content must stay > 0.0."""
    score = await score_image_quality(
        _FakeGetClient(_image_response(_colored_bg_image())),
        "https://example.com/lowbg.png",
    )
    assert score is not None and score > 0.0


@pytest.mark.asyncio
async def test_broken_image_is_rejected(allow_domains):
    """A host error is still a dead link (0.0)."""
    score = await score_image_quality(
        _FakeGetClient(_FakeResponse(status_code=404)),
        "https://example.com/missing.png",
    )
    assert score == 0.0


@pytest.mark.asyncio
async def test_invalid_content_type_is_rejected(allow_domains):
    """A non-image payload is still rejected (0.0)."""
    response = _FakeResponse(
        status_code=200,
        content=b"<html>not an image</html>",
        headers={"content-type": "text/html"},
    )
    score = await score_image_quality(
        _FakeGetClient(response), "https://example.com/page.html"
    )
    assert score == 0.0


@pytest.mark.asyncio
async def test_corrupt_image_bytes_are_rejected(allow_domains):
    """Bytes that are not a decodable image are still rejected (0.0)."""
    response = _FakeResponse(
        status_code=200,
        content=b"not really a png",
        headers={"content-type": "image/png"},
    )
    score = await score_image_quality(
        _FakeGetClient(response), "https://example.com/broken.png"
    )
    assert score == 0.0


# -------------------------------------------- check_image_url_online (size gate)

class _FakeHeadClient:
    def __init__(self, head_response):
        self._head_response = head_response

    async def head(self, url, headers=None, timeout=None, follow_redirects=True):
        return self._head_response


@pytest.mark.asyncio
async def test_oversized_image_is_rejected(allow_domains):
    """The online check must keep rejecting oversized images."""
    head = _FakeResponse(
        status_code=200,
        headers={
            "content-type": "image/png",
            "content-length": str(MAX_IMAGE_SIZE_BYTES + 1),
        },
    )
    ok, _content_type, _length = await check_image_url_online(
        _FakeHeadClient(head), "https://example.com/huge.png"
    )
    assert ok is False


# -------------------------------- background quality is separate from relevance

def test_irrelevant_image_is_rejected_by_relevance_not_background():
    """Product relevance stays enforced by the ranker, not the background score."""
    query_info = process_query("Tomato")
    relevance, _match_type = calculate_relevance(
        {
            "product_name": "Engine Motor Oil 5L",
            "brand": None,
            "category": "Automotive",
            "source": "DDGS Images",
            "image_url": "https://example.com/oil.jpg",
            "is_unbranded": True,
        },
        query_info,
    )
    assert relevance < MIN_RELEVANCE_THRESHOLD


def test_relevance_threshold_is_unchanged():
    """Guard: the ranking threshold must not be altered by this correction."""
    assert MIN_RELEVANCE_THRESHOLD == 0.70


# --------------------------------------- consumer filters keep non-white images

@pytest.mark.asyncio
async def test_drop_dead_images_keeps_low_background_image(monkeypatch):
    """_drop_dead_images() keeps a valid non-white image (> 0.0) and drops dead."""
    scores = {
        "https://example.com/white.png": 0.90,
        "https://example.com/colored.png": 0.01,
        "https://example.com/dead.png": 0.0,
    }

    async def fake_score(client, url, timeout=6.0):
        return scores[url]

    monkeypatch.setattr(search_api, "score_image_quality", fake_score)

    from app.schemas.image_schema import ImageResult

    images = [
        ImageResult(product_name="White", category="Other", image_url="https://example.com/white.png", source="DDGS Images", match_type="exact_product", relevance=0.95),
        ImageResult(product_name="Colored", category="Other", image_url="https://example.com/colored.png", source="DDGS Images", match_type="exact_product", relevance=0.95),
        ImageResult(product_name="Dead", category="Other", image_url="https://example.com/dead.png", source="DDGS Images", match_type="exact_product", relevance=0.95),
    ]
    result = await search_api._drop_dead_images(images, max_checks=3)
    names = [img.product_name for img in result]
    assert "Colored" in names
    assert "Dead" not in names


@pytest.mark.asyncio
async def test_search_pipeline_keeps_all_non_white_valid_images(monkeypatch):
    """End-to-end: 7 valid non-white images survive the quality filter (limit 5)."""
    urls = [f"https://example.com/img{i}.png" for i in range(7)]
    raw_results = [
        {
            "product_name": "Tomato",
            "brand": None,
            "category": "Fruits and Vegetables",
            "source": "DDGS Images",
            "image_url": url,
            "is_unbranded": True,
        }
        for url in urls
    ]

    async def fake_search_all(self, **kwargs):
        return list(raw_results)

    async def fake_score(client, url, timeout=6.0):
        # every valid image has a coloured (non-white) background
        return 0.01

    monkeypatch.setattr(ImageSearchManager, "search_all", fake_search_all)
    monkeypatch.setattr(image_search_mod, "score_image_quality", fake_score)

    service = ImageSearchService()
    response = await service.search("Tomato", limit=5)

    assert response.total_results == 5
    assert all(img.image_url in urls for img in response.results)


@pytest.mark.asyncio
async def test_white_background_images_are_still_preferred(monkeypatch):
    """Clean white-background images keep their existing preference order."""
    clean = ["https://example.com/clean1.png", "https://example.com/clean2.png"]
    weak = [f"https://example.com/weak{i}.png" for i in range(5)]
    urls = clean + weak
    raw_results = [
        {
            "product_name": "Tomato",
            "brand": None,
            "category": "Fruits and Vegetables",
            "source": "DDGS Images",
            "image_url": url,
            "is_unbranded": True,
        }
        for url in urls
    ]
    scores = {url: 0.90 for url in clean}
    scores.update({url: 0.05 for url in weak})

    async def fake_search_all(self, **kwargs):
        return list(raw_results)

    async def fake_score(client, url, timeout=6.0):
        return scores[url]

    monkeypatch.setattr(ImageSearchManager, "search_all", fake_search_all)
    monkeypatch.setattr(image_search_mod, "score_image_quality", fake_score)

    service = ImageSearchService()
    response = await service.search("Tomato", limit=5)

    assert response.total_results == 5
    returned = [img.image_url for img in response.results]
    assert returned[:2] == clean


@pytest.mark.asyncio
async def test_dead_images_are_dropped_in_search_pipeline(monkeypatch):
    """A dead link (0.0) must still be removed by the search pipeline."""
    urls = ["https://example.com/ok.png", "https://example.com/dead.png"]
    raw_results = [
        {
            "product_name": "Tomato",
            "brand": None,
            "category": "Fruits and Vegetables",
            "source": "DDGS Images",
            "image_url": url,
            "is_unbranded": True,
        }
        for url in urls
    ]
    scores = {"https://example.com/ok.png": 0.90, "https://example.com/dead.png": 0.0}

    async def fake_search_all(self, **kwargs):
        return list(raw_results)

    async def fake_score(client, url, timeout=6.0):
        return scores[url]

    monkeypatch.setattr(ImageSearchManager, "search_all", fake_search_all)
    monkeypatch.setattr(image_search_mod, "score_image_quality", fake_score)

    service = ImageSearchService()
    response = await service.search("Tomato", limit=5)

    returned = [img.image_url for img in response.results]
    assert "https://example.com/ok.png" in returned
    assert "https://example.com/dead.png" not in returned
