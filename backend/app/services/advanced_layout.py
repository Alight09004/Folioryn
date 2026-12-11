"""Optional, isolated Docling layout and Surya VLM page analysis.

The standard worker never imports or initializes model packages. Configure a
separate Python runtime explicitly; model failures leave existing page evidence
untouched. Surya uses Docling's maintained surya_ocr2_5 preset, not a second stack.
"""

import json
import os
import subprocess
import sys
from pathlib import Path


class LayoutUnavailable(RuntimeError):
    pass


def analyze_page(pdf_path: Path, page_number: int, engine: str = "docling") -> dict:
    if engine not in {"docling", "surya"} or page_number < 1:
        raise ValueError("Unsupported layout engine or page")
    executable = os.getenv("DOCUMENT_LAYOUT_PYTHON", "").strip()
    if not executable or not Path(executable).is_file():
        raise LayoutUnavailable("Optional layout runtime is not configured")
    if engine == "surya" and os.getenv("DOCUMENT_SURYA_ENABLED") != "1":
        raise LayoutUnavailable("Surya fallback is disabled")
    child_env = {"PATH": os.getenv("PATH", ""), "PYTHONPATH": str(Path(__file__).resolve().parents[2]),
                 "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1", "HF_HUB_DISABLE_XET": "1"}
    for name in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE"):
        if os.getenv(name):
            child_env[name] = os.environ[name]
    if engine == "surya":
        child_env["DOCUMENT_SURYA_URL"] = os.getenv("DOCUMENT_SURYA_URL", "")
    try:
        proc = subprocess.run([executable, "-m", "app.services.advanced_layout", "--worker",
            str(pdf_path), str(page_number), engine], capture_output=True, text=True,
            encoding="utf-8", errors="replace", env=child_env, shell=False,
            timeout=int(os.getenv("DOCUMENT_LAYOUT_TIMEOUT_SECONDS", "120")))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LayoutUnavailable("Optional layout process failed or timed out") from exc
    if proc.returncode:
        raise LayoutUnavailable("Optional layout process could not analyze this page")
    try:
        result = json.loads(proc.stdout)
    except (ValueError, TypeError) as exc:
        raise LayoutUnavailable("Optional layout output is invalid") from exc
    if result.get("page") != page_number or result.get("engine") != engine:
        raise LayoutUnavailable("Optional layout output does not match the requested page")
    return result


def _convert(pdf_path: Path, page_number: int, engine: str) -> dict:
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    if engine == "docling":
        options = PdfPipelineOptions(do_ocr=False, do_table_structure=False,
            document_timeout=float(os.getenv("DOCUMENT_LAYOUT_TIMEOUT_SECONDS", "120")) - 5)
    else:
        from urllib.parse import urlparse
        from docling.datamodel.pipeline_options import VlmConvertOptions, VlmPipelineOptions
        from docling.datamodel.vlm_engine_options import ApiVlmEngineOptions, VlmEngineType
        url = os.getenv("DOCUMENT_SURYA_URL", "")
        parsed = urlparse(url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
            raise LayoutUnavailable("Surya requires an explicit loopback inference server")
        options = VlmPipelineOptions(enable_remote_services=True,
            vlm_options=VlmConvertOptions.from_preset("surya_ocr2_5",
                engine_options=ApiVlmEngineOptions(engine_type=VlmEngineType.API_OPENAI,
                    url=url, timeout=int(os.getenv("DOCUMENT_LAYOUT_TIMEOUT_SECONDS", "120")) - 5)))
    converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
    converted = converter.convert(pdf_path, page_range=(page_number, page_number), raises_on_error=False)
    if str(converted.status).lower().split(".")[-1] != "success":
        raise LayoutUnavailable("Layout conversion was incomplete")
    regions = []
    for order, (item, depth) in enumerate(converted.document.iterate_items()):
        for provenance in getattr(item, "prov", ()):
            if provenance.page_no != page_number:
                continue
            bbox = provenance.bbox
            regions.append({"label": str(item.label), "text": getattr(item, "text", ""),
                "order": order, "depth": depth,
                "bbox": [bbox.l, bbox.t, bbox.r, bbox.b],
                "coord_origin": str(bbox.coord_origin)})
    return {"engine": engine, "page": page_number, "regions": regions}


if __name__ == "__main__":
    if len(sys.argv) != 5 or sys.argv[1] != "--worker":
        raise SystemExit(2)
    print(json.dumps(_convert(Path(sys.argv[2]), int(sys.argv[3]), sys.argv[4]), ensure_ascii=False))
