import pytest
from app.services.image_validator import (
    is_valid_url_syntax,
    normalize_image_url,
    deduplicate_results,
)


def test_is_valid_url_syntax():
    assert is_valid_url_syntax("https://images.openfoodfacts.org/images/products/123/front.jpg") is True
    assert is_valid_url_syntax("http://commons.wikimedia.org/wiki/Special:FilePath/Apple.png") is True
    assert is_valid_url_syntax("ftp://invalid-scheme.com/img.jpg") is False
    assert is_valid_url_syntax("not-a-url") is False
    assert is_valid_url_syntax("") is False
    assert is_valid_url_syntax(None) is False


def test_normalize_image_url():
    url_with_tracking = "https://example.com/images/apple.jpg?utm_source=google&ref=test"
    normalized = normalize_image_url(url_with_tracking)
    assert "utm_source" not in normalized
    assert "ref=" not in normalized
    assert "https://example.com/images/apple.jpg" in normalized


def test_deduplicate_results():
    results = [
        {"image_url": "https://example.com/photo.jpg?utm_source=app", "product_name": "Item 1"},
        {"image_url": "https://example.com/photo.jpg", "product_name": "Item 1 Duplicate"},
        {"image_url": "https://example.com/other.jpg", "product_name": "Item 2"},
    ]
    deduped = deduplicate_results(results)
    assert len(deduped) == 2
    assert deduped[0]["product_name"] == "Item 1"
    assert deduped[1]["product_name"] == "Item 2"
