"""Conservative, local language detection over bounded normalized text samples."""

from dataclasses import dataclass

from langdetect import DetectorFactory, LangDetectException, detect_langs

DetectorFactory.seed = 0

SUPPORTED_SOURCE_CODES = {"en", "fr", "vi", "ja", "ko", "zh", "zh-cn", "zh-tw"}

# Pinyin macrons/carons (ā ǎ ē ě ī ǐ ō ǒ ū ǔ ǖ ǘ ǚ ǜ) never exist in Vietnamese.
_PINYIN_ONLY_CHARS = set("āǎēěīǐōǒūǔǖǘǚǜĀǍĒĚĪǏŌǑŪǓǕǗǙǛ")
# Vietnamese-unique letters and hook/underdot vowels never exist in Pinyin.
_VIETNAMESE_ONLY_CHARS = set("ăâđêôơưĂÂĐÊÔƠƯảãạắằẳẵặấầẩẫậẻẽẹếềểễệỉĩịỏõọốồổỗộớờởỡợủũụứừửữựỷỹỵ"
                              "ẢÃẠẮẰẲẴẶẤẦẨẪẬẺẼẸẾỀỂỄỆỈĨỊỎÕỌỐỒỔỖỘỚỜỞỠỢỦŨỤỨỪỬỮỰỶỸỴ")


@dataclass(frozen=True)
class LanguageResult:
    code: str
    confidence: float
    warning: str | None = None


def normalize_language_code(raw: str | None) -> str:
    """Normalize BCP-47 / ISO tags without conflating bare 'zh' with Traditional Chinese."""
    cleaned = (raw or "").strip().lower().replace("_", "-")
    if not cleaned:
        return ""
    if cleaned in {"zh-cn", "zh-hans", "zh-sg", "zh-hans-cn", "zh-hans-sg"} or cleaned.startswith("zh-hans"):
        return "zh-cn"
    if cleaned in {"zh-tw", "zh-hant", "zh-hk", "zh-mo", "zh-hant-tw", "zh-hant-hk"} or cleaned.startswith("zh-hant"):
        return "zh-tw"
    base = cleaned.split("-")[0]
    aliases = {"jpn": "ja", "kor": "ko", "eng": "en", "fra": "fr", "fre": "fr", "vie": "vi", "zho": "zh", "chi": "zh"}
    return aliases.get(base, base)


def script_profile(text: str) -> dict[str, int]:
    """Count Unicode script characters across Kana, Hangul, Han, and Latin."""
    counts = {"kana": 0, "hangul": 0, "han": 0, "latin": 0}
    for ch in text:
        cp = ord(ch)
        if (0x3040 <= cp <= 0x309F) or (0x30A0 <= cp <= 0x30FF) or (0xFF66 <= cp <= 0xFF9F):
            counts["kana"] += 1
        elif (0xAC00 <= cp <= 0xD7AF) or (0x1100 <= cp <= 0x11FF) or (0x3130 <= cp <= 0x318F):
            counts["hangul"] += 1
        elif (0x4E00 <= cp <= 0x9FFF) or (0x3400 <= cp <= 0x4DBF):
            counts["han"] += 1
        elif ("A" <= ch <= "Z") or ("a" <= ch <= "z") or (0x00C0 <= cp <= 0x024F) or (0x1E00 <= cp <= 0x1EFF):
            counts["latin"] += 1
    return counts


def _extract_han_text(text: str) -> str:
    return "".join(
        ch for ch in text
        if (0x4E00 <= ord(ch) <= 0x9FFF) or (0x3400 <= ord(ch) <= 0x4DBF) or ch in "，。！？；：「」『』、"
    )


def ocr_languages_for_code(code: str, vertical: bool = False) -> str:
    """Select targeted Tesseract language packs based on detected language/script."""
    norm = normalize_language_code(code)
    if norm == "ja":
        return "jpn_vert+jpn+eng" if vertical else "jpn+eng"
    if norm == "ko":
        return "kor_vert+kor+eng" if vertical else "kor+eng"
    if norm == "zh-cn":
        return "chi_sim_vert+chi_sim+eng" if vertical else "chi_sim+eng"
    if norm == "zh-tw":
        return "chi_tra_vert+chi_tra+eng" if vertical else "chi_tra+eng"
    if norm == "zh":
        return "chi_sim+chi_tra+eng"
    if norm == "vi":
        return "vie+eng"
    if norm == "fr":
        return "fra+eng"
    if norm == "en":
        return "eng"
    return "eng+vie"


def _detect_han_variant(han_text: str, declared_code: str) -> tuple[str, float]:
    """Distinguish zh-cn vs zh-tw conservatively using Han-only text (never Pinyin)."""
    if declared_code in {"zh-cn", "zh-tw"}:
        return declared_code, 0.95
    if len(han_text) < 8:
        return "zh", 0.85
    try:
        candidates = detect_langs(han_text)
    except LangDetectException:
        candidates = []
    if candidates:
        norm = normalize_language_code(candidates[0].lang)
        prob = candidates[0].prob
        if norm in {"zh-cn", "zh-tw"} and prob >= 0.85:
            return norm, prob
    return "zh", 0.88


def detect_source_language(text: str, declared: str | None = None) -> LanguageResult:
    # Sampling at multiple positions catches mixed-language books without loading
    # another model or making a provider request. CJK text is denser per character.
    declared_code = normalize_language_code(declared)
    overall_scripts = script_profile(text[:4800])
    cjk_chars = overall_scripts["kana"] + overall_scripts["hangul"] + overall_scripts["han"]
    min_total_chars = 24 if cjk_chars >= 16 else 80
    min_alpha_chars = 16 if cjk_chars >= 16 else 50
    if len(text.strip()) < min_total_chars:
        return LanguageResult("und", 0.0, "source_language_insufficient_text")

    if overall_scripts["kana"] >= 15 and overall_scripts["hangul"] >= 15:
        return LanguageResult("mul", 0.95, "source_language_mixed")

    width = min(1600, len(text))
    starts = [0] if len(text) <= width else [0, (len(text) - width) // 2, len(text) - width]
    samples = [" ".join(text[start:start + width].split()) for start in starts]
    if any(sum(character.isalpha() for character in sample) < min_alpha_chars for sample in samples):
        return LanguageResult("und", 0.0, "source_language_insufficient_text")

    predictions: list[tuple[str, float]] = []
    for sample in samples:
        sp = script_profile(sample)
        has_pinyin = any(ch in _PINYIN_ONLY_CHARS for ch in sample)
        has_viet_unique = any(ch in _VIETNAMESE_ONLY_CHARS for ch in sample)

        # 1. Deterministic script signals prevent langdetect from confusing Kana/Hangul/Han+Pinyin with Vietnamese.
        if sp["kana"] >= 15 and sp["hangul"] >= 15:
            predictions.append(("mul", 0.95))
            continue
        if sp["kana"] >= 3:
            predictions.append(("ja", 0.99))
            continue
        if sp["hangul"] >= 5 and sp["kana"] == 0:
            predictions.append(("ko", 0.99))
            continue
        if sp["han"] >= 8 and not has_viet_unique:
            han_only = _extract_han_text(sample)
            zh_code, zh_prob = _detect_han_variant(han_only, declared_code)
            predictions.append((zh_code, zh_prob))
            continue

        # 2. Latin/Vietnamese/mixed text: guard against Pinyin-only false positives for Vietnamese.
        try:
            candidates = detect_langs(sample)
        except LangDetectException:
            candidates = []
        if candidates:
            norm_pred = normalize_language_code(candidates[0].lang)
            prob = candidates[0].prob
            if norm_pred == "vi" and has_pinyin and not has_viet_unique:
                if sp["han"] >= 3:
                    han_only = _extract_han_text(sample)
                    predictions.append(_detect_han_variant(han_only, declared_code))
                continue
            if norm_pred in {"zh-cn", "zh-tw"} and prob < 0.90:
                norm_pred = "zh"
            predictions.append((norm_pred, prob))

    confident = [(code, probability) for code, probability in predictions if probability >= 0.80]
    if not confident or len(confident) != len(starts):
        return LanguageResult("und", 0.0, "source_language_low_confidence")
    distinct = {code for code, _ in confident}
    if len(distinct) > 1:
        if distinct.issubset({"zh", "zh-cn", "zh-tw"}):
            code = "zh-cn" if "zh-cn" in distinct and "zh-tw" not in distinct else (
                "zh-tw" if "zh-tw" in distinct and "zh-cn" not in distinct else "zh"
            )
        else:
            return LanguageResult("mul", min(probability for _, probability in confident),
                                  "source_language_mixed")
    else:
        code = confident[0][0]

    zh_compatible = declared_code == "zh" and code in {"zh", "zh-cn", "zh-tw"}
    warning = (
        "source_language_metadata_conflict"
        if declared_code and not zh_compatible and declared_code != code
        else None
    )
    return LanguageResult(code, min(probability for _, probability in confident), warning)
