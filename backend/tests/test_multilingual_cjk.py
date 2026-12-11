"""Phase M1 Multilingual CJK Support tests: detection, OCR selection, structure, translation, and RAG."""

import json
from pathlib import Path
import zipfile

import pytest
from PIL import Image

from app.services import ocr_pdf, rag, retrieval, translation
from app.services.chunking import split_chapters
from app.services.normalization import build, strip_ruby_annotations
from app.services.parsers.base import ExtractionError
from app.services.parsers.epub import extract as epub_extract
from app.services.source_language import (
    detect_source_language,
    normalize_language_code,
    ocr_languages_for_code,
    script_profile,
)


def test_language_code_normalization_and_zh_safety():
    assert normalize_language_code("zh-Hans-CN") == "zh-cn"
    assert normalize_language_code("zh-Hant-TW") == "zh-tw"
    assert normalize_language_code("zh") == "zh"  # Never assume zh == Traditional Chinese
    assert normalize_language_code("ja-JP") == "ja"
    assert normalize_language_code("ko-KR") == "ko"


def test_cjk_language_detection_and_short_samples():
    ja = detect_source_language("吾輩は猫である。名前はまだ無い。どこで生れたかとんと見当がつかぬ。")
    ko = detect_source_language("어느 날 아침 민수는 오래된 서랍 속에서 낡은 편지를 발견했다.")
    zh_cn = detect_source_language("这是一个关于希望与坚持的故事。在寒冷的冬天里，老画家在墙上画下了最后一片叶子。")
    zh_tw = detect_source_language("這是一個關於希望與堅持的故事。在寒冷的冬天裡，老畫家在牆上畫下了最後一片葉子。", declared="zh")

    assert ja.code == "ja"
    assert ko.code == "ko"
    assert zh_cn.code in {"zh-cn", "zh"}
    assert zh_tw.code in {"zh-tw", "zh"}
    assert zh_tw.warning is None  # 'zh' metadata is compatible with zh-tw/zh-cn


def test_ocr_language_selection_never_silently_uses_eng_for_missing_cjk(monkeypatch):
    assert ocr_languages_for_code("ja") == "jpn+eng"
    assert ocr_languages_for_code("ja", vertical=True) == "jpn_vert+jpn+eng"
    assert ocr_languages_for_code("ko") == "kor+eng"
    assert ocr_languages_for_code("zh-cn") == "chi_sim+eng"
    assert ocr_languages_for_code("zh-tw") == "chi_tra+eng"
    assert ocr_languages_for_code("zh") == "chi_sim+chi_tra+eng"

    # When jpn is NOT installed, fail safely with ocr_language_unavailable rather than silently running eng
    monkeypatch.setattr(ocr_pdf, "available_ocr_languages", lambda: {"eng", "fra", "vie", "osd"})
    with pytest.raises(ExtractionError) as exc:
        ocr_pdf.ensure_ocr_languages_available("jpn+eng")
    assert exc.value.code == "ocr_language_unavailable"


def test_probe_image_script_identifies_japanese_when_packs_present(monkeypatch):
    monkeypatch.setattr(ocr_pdf, "available_ocr_languages", lambda: {"eng", "jpn", "kor", "chi_sim", "chi_tra"})
    monkeypatch.setattr(ocr_pdf, "_ocr", lambda img, spec: ("吾輩は猫である。", 88.0))
    img = Image.new("RGB", (100, 100), "white")
    assert ocr_pdf.probe_image_script(img) == "ja"


def test_epub_ruby_preserved_and_non_destructive_strip(tmp_path):
    path = tmp_path / "ja_ruby.epub"
    container = b'<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/book.opf"/></rootfiles></container>'
    opf = b'<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:language>ja</dc:language></metadata><manifest><item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c1"/></spine></package>'
    xhtml = '<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>第一章</h1><p><ruby>漢<rt>かん</rt>字<rt>じ</rt></ruby>の物語です。</p></body></html>'.encode("utf-8")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("META-INF/container.xml", container)
        z.writestr("OEBPS/book.opf", opf)
        z.writestr("OEBPS/c1.xhtml", xhtml)

    parsed = epub_extract(path)
    assert parsed.language == "ja"
    assert "漢(かん)字(じ)の物語です。" in parsed.blocks[1].text
    assert strip_ruby_annotations(parsed.blocks[1].text) == "漢字の物語です。"
    canonical = build("book-ja", "a" * 64, parsed)
    assert "漢(かん)字(じ)" in canonical.text


def test_cjk_chapter_headings_and_calibrated_unit_budget():
    ja_text = "第一章 始まり\n\n" + ("吾輩は猫である。" * 150) + "\n\n第二章 旅立ち\n\n" + ("名前はまだ無い。" * 150)
    chapters = split_chapters(ja_text)
    assert len(chapters) == 2

    ko_text = "제1장 시작\n\n" + ("어느 날 아침 편지를 발견했다." * 80) + "\n\n제2장 비밀\n\n" + ("아무도 몰랐다." * 80)
    assert len(split_chapters(ko_text)) == 2


def test_translation_prompt_includes_cjk_honorific_and_pronoun_guidance():
    assert "honorifics" in translation.TRANSLATION_SYSTEM_PROMPT.lower()
    assert "japanese, korean, and chinese" in translation.TRANSLATION_SYSTEM_PROMPT.lower()


def test_multilingual_rag_eval_preserves_original_cjk_script(monkeypatch):
    dataset = json.loads(
        (Path(__file__).resolve().parent / "eval_datasets" / "multilingual_rag_v1.json").read_text(encoding="utf-8")
    )
    for case in dataset["cases"]:
        mock_hits = [
            {
                "score": 0.82,
                "book_id": f"book-{case['id']}",
                "filename": f"{case['language']}.txt",
                "chapter": 1,
                "chunk_index": 0,
                "text": case["passage"],
                "source_locator": {"format": "txt"},
            }
        ]
        monkeypatch.setattr(rag, "search_book", lambda **kwargs: mock_hits)
        monkeypatch.setattr(
            rag,
            "generate_answer",
            lambda question, context, c=case: rag.AnswerDraft(
                answer=f"Theo đoạn trích, {c['must_contain_any'][0]} là thông tin được nêu rõ [S1].",
                sufficient_evidence=True,
                citation_ids=["S1"],
            ),
        )
        res = rag.ask_book(case["question"], f"book-{case['id']}")
        assert res["status"] == "answered"
        assert case["expected_script_sample"] in res["citations"][0]["text"]


def test_chinese_pinyin_with_english_header_not_misclassified_as_vietnamese():
    pinyin_pdf_text = (
        "Lesson 1: Greeting and Family\n"
        "Nǐ hǎo! Wǒ shì xuéshēng. Tā shì lǎoshī. Xièxie nǐ! Zàijiàn!\n"
        "你好！我是学生。他是老师。谢谢你！再见！\n"
        "Bàba māma hěn hǎo. Wǒmen dōu xǐhuan xuéxí Zhōngwén.\n"
        "爸爸妈妈很好。我们都喜欢学习中文。\n"
    ) * 4
    detected = detect_source_language(pinyin_pdf_text)
    assert detected.code in {"zh-cn", "zh"}
    assert detected.code != "vi"


def test_real_vietnamese_still_detected_accurately():
    vi_text = (
        "Buổi sáng mùa đông năm ấy, cô gái trẻ ngồi bên khung cửa sổ nhìn những chiếc lá cuối cùng "
        "trên bức tường gạch cũ kỹ ngoài sân trong cơn gió lạnh buốt giá. "
    ) * 2
    assert detect_source_language(vi_text).code == "vi"


def test_chinese_without_pinyin_traditional_and_mixed_en_zh():
    zh_plain = "这是一个关于希望与坚持的故事。在寒冷的冬天里，老画家在墙上画下了最后一片叶子。" * 2
    zh_trad = "這是一個關於希望與堅持的故事。在寒冷的冬天裡，老畫家在牆上畫下了最後一片葉子。" * 2
    zh_en = (
        "Chapter 1 Introduction. In this bilingual edition we read: "
        "老画家在暴风雨的夜晚画下了最后一片叶子，让年轻的女孩重新燃起了生活的勇气。"
    ) * 2
    assert detect_source_language(zh_plain).code in {"zh-cn", "zh"}
    assert detect_source_language(zh_trad).code in {"zh-tw", "zh"}
    assert detect_source_language(zh_en).code in {"zh-cn", "zh"}


def test_manual_source_language_override_endpoint_unlocks_translation():
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.core.database import Base, get_db
    from app.core.rate_limit import reset_rate_limits
    from app.main import app

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    reset_rate_limits()
    headers = {"X-Folioryn-Request": "1", "Origin": "http://127.0.0.1:3000"}
    try:
        with TestClient(app) as client:
            reg = client.post(
                "/auth/register",
                json={"email": "pinyin@example.test", "password": "amber lantern by the quiet lake"},
                headers=headers,
            )
            assert reg.status_code == 201
            # Upload a book that might have been misclassified earlier and override to zh-cn
            up = client.post(
                "/storage/upload",
                files={"file": ("pinyin-sample.txt", "你好！我是学生。Nǐ hǎo!".encode("utf-8"))},
                headers=headers,
            )
            assert up.status_code == 201
            book_id = up.json()["book"]["id"]
            patched = client.patch(
                f"/storage/books/{book_id}",
                json={"source_language": "zh-CN"},
                headers=headers,
            )
            assert patched.status_code == 200
            assert patched.json()["source_language"] == "zh-cn"
    finally:
        reset_rate_limits()
        app.dependency_overrides.clear()
        engine.dispose()


def test_real_little_red_riding_hood_pinyin_pdf_if_present():
    pdf_path = Path(__file__).resolve().parents[1] / "data" / "dev-smoke" / "little-red-riding-hood-e5b08fe7baa2e5b8bd_script_part-21.pdf"
    if not pdf_path.exists():
        pytest.skip("Dev-smoke Chinese+Pinyin PDF fixture not present")
    from app.services.parsers.pdf import extract as pdf_extract

    res = pdf_extract(pdf_path)
    full = "\n".join(b.text for b in res.blocks)
    detected = detect_source_language(full)
    assert detected.code == "zh-cn"
    assert "狼就自己开门进去了" in full


def test_mixed_korean_and_japanese_detected_as_multilingual():
    mixed_text = (
        "토끼와 거북이 어느 따뜻한 봄날, 토끼가 자기의 빠른 걸음을 자랑하며 거북이를 놀렸습니다. "
        "ウサギはピョンピョンと跳ねて、あっという間に山の中腹に到着しました。"
    )
    res = detect_source_language(mixed_text)
    assert res.code == "mul"
    assert res.warning == "source_language_mixed"
