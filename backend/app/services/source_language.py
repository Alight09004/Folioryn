"""Conservative, local language detection over bounded normalized text samples."""

from dataclasses import dataclass

from langdetect import DetectorFactory, LangDetectException, detect_langs

DetectorFactory.seed = 0

SUPPORTED_SOURCE_CODES = {"en", "fr", "vi", "ja", "ko", "zh", "zh-cn", "zh-tw"}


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


def detect_source_language(text: str, declared: str | None = None) -> LanguageResult:
    # Sampling at multiple positions catches mixed-language books without loading
    # another model or making a provider request. CJK text is denser per character.
    overall_scripts = script_profile(text[:4800])
    cjk_chars = overall_scripts["kana"] + overall_scripts["hangul"] + overall_scripts["han"]
    min_total_chars = 24 if cjk_chars >= 20 else 80
    min_alpha_chars = 20 if cjk_chars >= 20 else 50
    if len(text.strip()) < min_total_chars:
        return LanguageResult("und", 0.0, "source_language_insufficient_text")

    width = min(1600, len(text))
    starts = [0] if len(text) <= width else [0, (len(text) - width) // 2, len(text) - width]
    samples = [" ".join(text[start:start + width].split()) for start in starts]
    if any(sum(character.isalpha() for character in sample) < min_alpha_chars for sample in samples):
        return LanguageResult("und", 0.0, "source_language_insufficient_text")

    predictions: list[tuple[str, float]] = []
    for sample in samples:
        sp = script_profile(sample)
        # Deterministic script signals prevent langdetect from confusing short Japanese/Korean with Chinese.
        if sp["kana"] >= 3:
            predictions.append(("ja", 0.99))
            continue
        if sp["hangul"] >= 5 and sp["kana"] == 0:
            predictions.append(("ko", 0.99))
            continue
        try:
            candidates = detect_langs(sample)
        except LangDetectException:
            candidates = []
        if candidates:
            norm_pred = normalize_language_code(candidates[0].lang)
            prob = candidates[0].prob
            # Shared Han characters cannot reliably separate zh-cn vs zh-tw at marginal prob.
            if norm_pred in {"zh-cn", "zh-tw"} and prob < 0.90:
                norm_pred = "zh"
            predictions.append((norm_pred, prob))

    confident = [(code, probability) for code, probability in predictions if probability >= 0.80]
    if not confident or len(confident) != len(starts):
        return LanguageResult("und", 0.0, "source_language_low_confidence")
    distinct = {code for code, _ in confident}
    if len(distinct) > 1:
        # Collapse zh-cn/zh-tw/zh variations into conservative 'zh' rather than 'mul'
        if distinct.issubset({"zh", "zh-cn", "zh-tw"}):
            code = "zh"
        else:
            return LanguageResult("mul", min(probability for _, probability in confident),
                                  "source_language_mixed")
    else:
        code = confident[0][0]

    declared_code = normalize_language_code(declared)
    zh_compatible = declared_code == "zh" and code in {"zh", "zh-cn", "zh-tw"}
    warning = (
        "source_language_metadata_conflict"
        if declared_code and not zh_compatible and declared_code != code
        else None
    )
    return LanguageResult(code, min(probability for _, probability in confident), warning)
