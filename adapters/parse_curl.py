"""Build copy-paste curl snippets for reproducing a task's OCR call.

Kept outside server.py / ocr_engines.py so debug helpers stay isolated.
"""
from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any


def _q(value: str) -> str:
    return shlex.quote(value)


def _guess_filename(task: dict[str, Any]) -> str:
    name = task.get("name") or task.get("fileName") or "document.bin"
    name = str(name).strip() or "document.bin"
    return Path(name).name


def build_local_parse_curl(
    *,
    base_url: str,
    model_id: str,
    source_path: Path | None,
    filename: str,
    form_fields: dict[str, str] | None = None,
) -> str:
    endpoint = f"{base_url.rstrip('/')}/api/parse"
    lines = [
        f"curl -sS -X POST {_q(endpoint)} \\",
        f"  -F {_q(f'modelId={model_id}')} \\",
    ]
    if source_path and source_path.exists():
        lines.append(f"  -F {_q(f'file=@{source_path};filename={filename}')} \\")
    else:
        lines.append(f"  -F {_q(f'file=@/path/to/{filename}')} \\")
    for key, value in (form_fields or {}).items():
        if key in {"modelId", "file"}:
            continue
        lines.append(f"  -F {_q(f'{key}={value}')} \\")
    text = "\n".join(lines)
    return text[:-2] if text.endswith(" \\") else text


def build_upstream_parser_file2md_curl(*, engine_url: str, model_name: str, max_pages: int) -> str:
    sample = {
        "fileUrl": "http://127.0.0.1:9000/bucket/paddleocr-local/<uuid>/page-0001.png",
        "fileName": "page-0001.png",
        "modelName": model_name or "deep_pdf2md",
        "taskType": "kb",
        "needOrigin": False,
        "start": 0,
        "end": int(max_pages or 50),
    }
    payload = json.dumps(sample, ensure_ascii=False, indent=2)
    return "\n".join([
        "# Upstream /utils/file2md (fileUrl only; do not send fileBytes).",
        "# Adapter uploads each page PNG to MinIO, then parser downloads that URL.",
        "# MinIO: test-agentspro-cn / test / paddleocr-local/{uuid}/{page}.png",
        f"curl -sS -X POST {_q(engine_url)} \\",
        "  -H 'Content-Type: application/json' \\",
        f"  -d {_q(payload)}",
    ])


def build_parse_curl_text(
    *,
    task: dict[str, Any],
    base_url: str,
    source_path: Path | None,
    engine: Any | None,
) -> str:
    model_id = str(task.get("modelId") or (getattr(engine, "id", None) if engine else "") or "")
    filename = _guess_filename(task)
    sections = [
        "# === Local WebUI /api/parse ===",
        build_local_parse_curl(
            base_url=base_url,
            model_id=model_id or "MODEL_ID",
            source_path=source_path,
            filename=filename,
        ),
    ]
    protocol = getattr(engine, "protocol", None) if engine else None
    if protocol == "parser-file2md" and engine is not None:
        sections.extend([
            "",
            "# === Upstream parser-file2md ===",
            build_upstream_parser_file2md_curl(
                engine_url=str(engine.url),
                model_name=str(getattr(engine, "model", "") or "deep_pdf2md"),
                max_pages=int(getattr(engine, "maxPages", 50) or 50),
            ),
        ])
    elif engine is not None and getattr(engine, "url", None):
        sections.extend([
            "",
            f"# Upstream engine protocol={protocol} url={engine.url}",
            f"# (no specialized curl template for protocol={protocol})",
        ])
    return "\n".join(sections).strip() + "\n"
