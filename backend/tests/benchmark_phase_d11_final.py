"""Opt-in, local OCR quality probe against generated PDFs with known text.

Run from backend: ./.venv/Scripts/python.exe tests/benchmark_phase_d11_final.py
No network, database, object store, vector store, or LLM calls.
"""

import io
import json
from pathlib import Path
import sys
import tempfile
import unicodedata

from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
load_dotenv(Path(__file__).resolve().parents[1] / ".env")
from app.services.ocr_pdf import extract_page, open_documents
from benchmark_phase_d11_ocr import distance
from d11_pdf_fixtures import font_path, image_pdf


def metric(actual: str, truth: str) -> dict:
    actual = " ".join(unicodedata.normalize("NFC", actual).split())
    truth = " ".join(unicodedata.normalize("NFC", truth).split())
    return {"cer": round(distance(actual, truth) / max(1, len(truth)), 4),
            "wer": round(distance(actual.split(), truth.split()) / max(1, len(truth.split())), 4),
            "recognized_characters": len(actual)}


def picture(lines: list[str], *, low_res=False, noise=False, skew=False, columns=False):
    size = (400, 533) if low_res else (1200, 1600)
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(font_path(), 15 if low_res else 40)
    if columns:
        half = len(lines) // 2
        for i, line in enumerate(lines[:half]):
            draw.text((50, 65 + i * 85), line, font=font, fill="black")
        for i, line in enumerate(lines[half:]):
            draw.text((640, 65 + i * 85), line, font=font, fill="black")
    else:
        for i, line in enumerate(lines):
            draw.text((25 if low_res else 70, 65 + i * (55 if low_res else 85)),
                      line, font=font, fill="black")
    if noise:
        import random
        randomizer = random.Random(411)
        for _ in range(60000):
            x, y = randomizer.randrange(size[0]), randomizer.randrange(size[1])
            draw.point((x, y), fill=(randomizer.randrange(70, 220),) * 3)
        image = image.filter(ImageFilter.GaussianBlur(1.1))
    if skew:
        image = image.rotate(6.0, expand=False, fillcolor="white")
    if low_res:
        image = image.resize((1200, 1600), Image.Resampling.BILINEAR)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=60 if low_res else 82)
    image.close()
    return buffer.getvalue()


def main():
    english = ["Mara carried the silver compass across the bridge.",
               "Ilya followed the northern lighthouse at dawn.",
               "The old map revealed a passage beneath the harbor."]
    vietnamese = ["Nguyễn nhìn chiếc la bàn bên dòng sông.",
                  "Trăng sáng trên cánh đồng và ngọn hải đăng.",
                  "Tiếng Việt có dấu cần được giữ nguyên."]
    french = ["Le trésor des humbles demeure dans la mémoire.",
              "Élise cherche la lumière près du vieux château."]
    cases = {
        "low_resolution_en": (["Mara found a compass.", "Ilya crossed a bridge.",
                               "The northern light shone."], dict(low_res=True), "eng"),
        "noise_blur_en": (english, dict(noise=True), "eng"),
        "skew_en": (english, dict(skew=True), "eng"),
        "multilingual_vi_en": (vietnamese + english[:1], {}, "vie+eng"),
        "french_diacritics": (french, {}, "fra+eng"),
        "two_column_proxy": (["Mara found the map.", "Ilya crossed the sea.",
                              "The compass turned.", "A lantern went dark."],
                             dict(columns=True), "eng"),
    }
    results = {}
    with tempfile.TemporaryDirectory(prefix="d11-quality-") as directory:
        for name, (lines, options, language) in cases.items():
            path = Path(directory) / (name + ".pdf")
            path.write_bytes(image_pdf([picture(lines, **options)]))
            native, rendered = open_documents(path)
            try:
                result = extract_page(native.pages[0], rendered, 1, language)
                results[name] = {**metric(" ".join(block.text for block in result.blocks), " ".join(lines)),
                                 "method": result.method, "needs_review": result.needs_review,
                                 "warnings": result.warnings}
            finally:
                native.close()
                rendered.close()
        # A real native PDF text layer and a separate scanned image region.
        path = Path(directory) / "hybrid.pdf"
        path.write_bytes(image_pdf([picture(["Caption hidden in an image."])],
                                   native_prefix="Native chapter heading", image_box=(60, 50, 420, 550)))
        native, rendered = open_documents(path)
        try:
            result = extract_page(native.pages[0], rendered, 1, "eng")
            text = " ".join(block.text for block in result.blocks)
            results["hybrid_native_image"] = {"method": result.method,
                "native_present": "Native chapter heading" in text,
                "image_text_present": "Caption hidden in an image" in text,
                "needs_review": result.needs_review, "warnings": result.warnings}
        finally:
            native.close()
            rendered.close()
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
