"""parser `/utils/file2md` 适配器（同步 HTTP，无回调）。

远端该接口主要靠 fileUrl：由 parser 侧自行下载文件。
本机上传的 PDF/图片对远端不可达，因此页图先经 MinIO 换成可达 URL
再提交（见 adapters.minio_upload）。实现放在 adapters/，不混入
ocr_engines.py 核心协议。
"""
from __future__ import annotations

import asyncio
import io
import logging
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import HTTPException
from PIL import Image

from adapters.minio_upload import load_minio_settings, upload_bytes

logger = logging.getLogger(__name__)


def _guess_filename(file_type: int, options: dict) -> str:
    name = (options or {}).get("fileName") or (options or {}).get("filename")
    if isinstance(name, str) and name.strip():
        return name.strip()
    return "document.pdf" if file_type == 0 else "document.png"


def _iter_image_payloads(
    content: bytes, file_type: int, config, options: dict | None = None
) -> list[tuple[str, bytes]]:
    """拆成 file2md 要用的 (fileName, bytes)。

    图片原样；PDF 先按页渲成 PNG。这些字节随后会上传 MinIO，
    因为远端只认可达的 fileUrl，不走本机路径。
    """
    if file_type == 1:
        name = _guess_filename(1, options or {})
        if "." not in name:
            name = f"{name}.png"
        return [(name, content)]

    import fitz

    try:
        document = fitz.open(stream=content, filetype="pdf")
    except Exception as exc:
        raise HTTPException(400, "Invalid PDF") from exc

    units: list[tuple[str, bytes]] = []
    with document:
        if document.needs_pass or not len(document):
            raise HTTPException(400, "PDF is encrypted or empty")
        if len(document) > config.maxPages:
            raise HTTPException(413, "PDF exceeds engine maxPages; reduce the batch size")
        scale = config.pdfDpi / 72
        for index, page in enumerate(document):
            width = int(page.rect.width * scale) + 1
            height = int(page.rect.height * scale) + 1
            if width * height > config.maxPixels:
                raise HTTPException(413, "PDF page exceeds engine maxPixels")
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            units.append((f"page-{index + 1:04d}.png", pix.tobytes("png")))
    return units


def _normalize_image_bytes(content: bytes) -> bytes:
    try:
        with Image.open(io.BytesIO(content)) as source:
            output = io.BytesIO()
            source.convert("RGB").save(output, format="PNG")
            return output.getvalue()
    except Exception:
        return content


def _build_request(config, file_name: str, *, file_url: str) -> dict[str, Any]:
    # 远端只认 fileUrl（自行下载）；不传 fileBytes。
    payload: dict[str, Any] = {
        "fileUrl": file_url,
        "fileName": file_name,
        "taskType": "kb",
        "needOrigin": False,
        "start": 0,
        "end": int(getattr(config, "maxPages", 50) or 50),
    }
    model_name = (getattr(config, "model", None) or "").strip()
    if model_name:
        payload["modelName"] = model_name
    return payload


async def _resolve_file_url(file_name: str, file_bytes: bytes) -> str:
    """页图上传 MinIO，返回远端 parser 能拉取的 fileUrl。"""
    settings = load_minio_settings()
    if settings is None:
        raise HTTPException(
            503,
            "MinIO upload is required for parser-file2md (set PARSER_FILE2MD_MINIO_*)",
        )
    try:
        return await asyncio.to_thread(
            upload_bytes,
            data=file_bytes,
            file_name=file_name,
            content_type="image/png",
            settings=settings,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("MinIO upload failed for %s", file_name)
        raise HTTPException(502, f"Failed to upload page image to MinIO: {exc}") from exc


async def _post_file2md(client: httpx.AsyncClient, config, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        response = await client.post(config.url, json=payload, headers=config.headers())
        response.raise_for_status()
        data = response.json()
    except httpx.TimeoutException as exc:
        raise HTTPException(504, "OCR service request timed out") from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f"OCR service returned HTTP {exc.response.status_code}") from exc
    except httpx.RequestError as exc:
        raise HTTPException(502, "Could not connect to OCR service") from exc
    except ValueError as exc:
        raise HTTPException(502, "OCR service returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise HTTPException(502, "OCR service returned invalid JSON")
    return data


async def _resolve_content(client: httpx.AsyncClient, config, data: dict[str, Any]) -> str:
    content = data.get("content")
    if isinstance(content, str) and content.strip():
        return content

    result_url = data.get("resultUrl") or data.get("ocrResultUrl")
    if not isinstance(result_url, str) or not result_url.strip():
        return ""

    parsed = urlparse(result_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise HTTPException(502, "OCR service returned an invalid resultUrl")

    try:
        response = await client.get(result_url, headers=config.headers())
        response.raise_for_status()
        text = response.text
    except httpx.TimeoutException as exc:
        raise HTTPException(504, "OCR resultUrl fetch timed out") from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f"OCR resultUrl returned HTTP {exc.response.status_code}") from exc
    except httpx.RequestError as exc:
        raise HTTPException(502, "Could not fetch OCR resultUrl") from exc

    # Large-result path may return JSON wrapping markdown.
    try:
        imported = response.json()
        if isinstance(imported, dict):
            nested = imported.get("content")
            if isinstance(nested, str) and nested.strip():
                return nested
    except ValueError:
        pass
    return text if isinstance(text, str) else ""


def _images_from_response(data: dict[str, Any]) -> dict[str, str]:
    images: dict[str, str] = {}
    urls = data.get("imageUrls")
    if not isinstance(urls, list):
        return images
    for index, url in enumerate(urls):
        if isinstance(url, str) and url.strip():
            images[f"img_{index}"] = url
    return images


def _to_document_pages(markdown_parts: list[str], images: dict[str, str]) -> dict[str, Any]:
    from ocr_engines import document_result

    pages = []
    for index, text in enumerate(markdown_parts):
        page_images = images if index == 0 else {}
        pages.append({
            "pageIndex": index,
            "markdown": {"text": text, "images": page_images},
            "prunedResult": {},
        })
    if not pages:
        raise HTTPException(502, "OCR service returned no document pages")
    return document_result(pages)


async def parser_file2md_adapter(client, config, content, file_type, options):
    """Recognize via parser `/utils/file2md` and normalize to WebUI document schema."""
    options = options or {}
    units = _iter_image_payloads(content, file_type, config, options)
    if file_type == 1:
        units = [(units[0][0], _normalize_image_bytes(units[0][1]))]

    markdown_parts: list[str] = []
    images: dict[str, str] = {}

    for file_name, file_bytes in units:
        file_url = await _resolve_file_url(file_name, file_bytes)
        payload = _build_request(config, file_name, file_url=file_url)
        data = await _post_file2md(client, config, payload)
        text = await _resolve_content(client, config, data)
        if not text.strip():
            logger.warning("parser-file2md empty content for %s", file_name)
            continue
        markdown_parts.append(text)
        images.update(_images_from_response(data))

    if not markdown_parts:
        raise HTTPException(502, "OCR service returned no recognition text")
    return _to_document_pages(markdown_parts, images)
