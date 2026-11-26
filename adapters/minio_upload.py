"""临时页图上传 MinIO，供远端 file2md 拉取。

适用场景：远端 parser 只接受可下载的 fileUrl（不认本机路径，
也不靠把整份文件塞进请求体）。本机 WebUI 先把页图传到 MinIO，
再把公网/内网可达的 URL 填进 fileUrl。

凭证与地址一律走环境变量 PARSER_FILE2MD_MINIO_*，勿写定密钥。
"""
from __future__ import annotations

import io
import logging
import os
import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MinioUploadSettings:
    endpoint: str
    access_key: str
    secret_key: str
    bucket: str
    prefix: str
    secure: bool
    public_base_url: str


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def load_minio_settings() -> MinioUploadSettings | None:
    """Return settings when MinIO upload is enabled; None to skip upload."""
    enabled = _env("PARSER_FILE2MD_MINIO_ENABLED", "1").lower()
    if enabled in {"0", "false", "no", "off"}:
        return None

    endpoint = _env("PARSER_FILE2MD_MINIO_ENDPOINT")
    access_key = _env("PARSER_FILE2MD_MINIO_ACCESS_KEY")
    secret_key = _env("PARSER_FILE2MD_MINIO_SECRET_KEY")
    bucket = _env("PARSER_FILE2MD_MINIO_BUCKET", "test")
    prefix = _env("PARSER_FILE2MD_MINIO_PREFIX", "paddleocr-local").strip("/")
    secure_raw = _env("PARSER_FILE2MD_MINIO_SECURE", "")
    public_base = _env("PARSER_FILE2MD_MINIO_PUBLIC_BASE_URL")

    if not endpoint or not access_key or not secret_key or not bucket:
        logger.warning("MinIO upload skipped: incomplete PARSER_FILE2MD_MINIO_* config")
        return None

    parsed = urlsplit(endpoint if "://" in endpoint else f"http://{endpoint}")
    host = parsed.hostname or ""
    if not host:
        logger.warning("MinIO upload skipped: invalid endpoint %r", endpoint)
        return None
    port = parsed.port
    client_endpoint = f"{host}:{port}" if port else host
    secure = secure_raw.lower() in {"1", "true", "yes", "on"} if secure_raw else (
        parsed.scheme == "https"
    )
    if not public_base:
        origin = f"{parsed.scheme or 'http'}://{client_endpoint}"
        public_base = f"{origin}/{bucket}"
    return MinioUploadSettings(
        endpoint=client_endpoint,
        access_key=access_key,
        secret_key=secret_key,
        bucket=bucket,
        prefix=prefix,
        secure=secure,
        public_base_url=public_base.rstrip("/"),
    )


def upload_bytes(
    *,
    data: bytes,
    file_name: str,
    content_type: str = "image/png",
    settings: MinioUploadSettings | None = None,
) -> str:
    """Upload object and return a publicly reachable HTTP URL."""
    from minio import Minio

    cfg = settings or load_minio_settings()
    if cfg is None:
        raise RuntimeError("MinIO upload is disabled or not configured")

    safe_name = file_name.replace("\\", "/").split("/")[-1] or "page.png"
    object_name = f"{cfg.prefix}/{uuid.uuid4().hex}/{safe_name}"
    client = Minio(
        cfg.endpoint,
        access_key=cfg.access_key,
        secret_key=cfg.secret_key,
        secure=cfg.secure,
    )
    client.put_object(
        cfg.bucket,
        object_name,
        io.BytesIO(data),
        length=len(data),
        content_type=content_type,
    )
    url = f"{cfg.public_base_url}/{object_name}"
    logger.info("Uploaded OCR page to MinIO: %s (%d bytes)", url, len(data))
    return url
