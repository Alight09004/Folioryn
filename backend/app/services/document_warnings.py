"""Stable user-facing grouping for legacy and new extraction warnings."""

import re
from collections import defaultdict


_INFO = {"blank", "illustration", "decorative_or_small_image", "repeated_running_header",
         "repeated_running_footer", "printed_page_label_unverified", "cover_ocr_requires_source_review"}
_RECOVERED = {"duplicate_ocr_region_recovered", "overlapping_text_recovered",
              "layout_agreement_recovered", "human_transcription_reviewed",
              "nontext_page_reviewed"}
_REVIEW = {"paragraph_geometry_unverified", "hybrid_reading_order_review",
           "multi_column_scan_review", "skewed_scan_review", "low_ocr_confidence",
           "unreliable_text_layer", "overlapping_text_candidate_selected",
           "outline_heading_ambiguous",
           "outline_heading_not_visible"}
_BLOCK = {"unverified_image", "empty_text", "vector_content_unverified",
          "overlapping_text_layers", "semantic_chapters_unverified",
          "page_extraction_unresolved"}


def classify_warning(raw: str) -> dict:
    match = re.fullmatch(r"(.+?)_page:(\d+)", raw)
    code, page = (match.group(1), int(match.group(2))) if match else (raw.split(":", 1)[0], None)
    severity = ("informational" if code in _INFO else
                "recovered" if code in _RECOVERED else
                "integrity_blocked" if code in _BLOCK else
                "review_required" if code in _REVIEW else "review_recommended")
    return {"code": code, "page": page, "severity": severity,
            "root_cause": code, "recovery_status": "recovered" if code in _RECOVERED else "unresolved",
            "review_required": severity in {"review_required", "integrity_blocked"},
            "blocks_publication": severity == "integrity_blocked"}


def summarize_warnings(warnings: list[str]) -> list[dict]:
    groups: dict[tuple[str, str], set[int | None]] = defaultdict(set)
    for raw in warnings:
        item = classify_warning(raw)
        groups[(item["code"], item["severity"])].add(item["page"])
    summaries = []
    for (code, severity), pages in sorted(groups.items()):
        sample = classify_warning(f"{code}_page:1")
        summaries.append({"code": code, "severity": severity,
            "root_cause": sample["root_cause"],
            "recovery_status": sample["recovery_status"],
            "review_required": sample["review_required"],
            "blocks_publication": sample["blocks_publication"],
            "count": len(pages),
            "pages": sorted(page for page in pages if page is not None)})
    return summaries
