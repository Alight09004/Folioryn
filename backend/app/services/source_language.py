"""Conservative, local language detection over bounded normalized text samples."""

from dataclasses import dataclass

from langdetect import DetectorFactory, LangDetectException, detect_langs

DetectorFactory.seed = 0


@dataclass(frozen=True)
class LanguageResult:
    code: str
    confidence: float
    warning: str | None = None


def detect_source_language(text: str, declared: str | None = None) -> LanguageResult:
    # Sampling at multiple positions catches mixed-language books without loading
    # another model or making a provider request. The probabilities are estimates.
    # Do not duplicate/split an entire long book just to infer its language.
    if len(text) < 80:
        return LanguageResult("und", 0.0, "source_language_insufficient_text")
    width = min(1600, len(text))
    starts = [0] if len(text) <= width else [0, (len(text) - width) // 2, len(text) - width]
    samples = [" ".join(text[start:start + width].split()) for start in starts]
    if any(sum(character.isalpha() for character in sample) < 50 for sample in samples):
        return LanguageResult("und", 0.0, "source_language_insufficient_text")
    predictions: list[tuple[str, float]] = []
    for sample in samples:
        try:
            candidates = detect_langs(sample)
        except LangDetectException:
            candidates = []
        if candidates:
            predictions.append((candidates[0].lang, candidates[0].prob))
    confident = [(code, probability) for code, probability in predictions if probability >= 0.80]
    if not confident or len(confident) != len(starts):
        return LanguageResult("und", 0.0, "source_language_low_confidence")
    distinct = {code for code, _ in confident}
    if len(distinct) > 1:
        return LanguageResult("mul", min(probability for _, probability in confident),
                              "source_language_mixed")
    code = confident[0][0]
    declared_code = (declared or "").strip().lower().split("-")[0]
    warning = "source_language_metadata_conflict" if declared_code and declared_code != code else None
    return LanguageResult(code, min(probability for _, probability in confident), warning)
