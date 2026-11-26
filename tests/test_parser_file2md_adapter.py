"""Unit tests for adapters.parser_file2md (no live network)."""
import pytest
from fastapi import HTTPException

from adapters import parser_file2md as adapter


def test_build_request_uses_file_url_only():
    class Cfg:
        model = "deep_pdf2md"
        maxPages = 20

    url = "http://127.0.0.1:9000/test/paddleocr-local/abc/a.png"
    payload = adapter._build_request(Cfg(), "a.png", file_url=url)
    assert payload["fileName"] == "a.png"
    assert payload["modelName"] == "deep_pdf2md"
    assert payload["fileUrl"] == url
    assert "fileBytes" not in payload


def test_images_from_response():
    assert adapter._images_from_response({"imageUrls": ["http://x/a.png", 1]}) == {
        "img_0": "http://x/a.png"
    }


def test_to_document_pages_requires_text():
    with pytest.raises(HTTPException) as exc:
        adapter._to_document_pages([], {})
    assert exc.value.status_code == 502


def test_to_document_pages_joins_markdown():
    result = adapter._to_document_pages(["page-a", "page-b"], {"img_0": "http://x/a.png"})
    assert "page-a" in result["markdown"]
    assert "page-b" in result["markdown"]
    assert result["images"]["img_0"] == "http://x/a.png"
    assert len(result["layoutParsingResults"]) == 2
