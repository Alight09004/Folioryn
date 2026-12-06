from app.services.source_language import detect_source_language


ENGLISH = (
    "The old bridge crossed the river beneath a quiet sky. Mara waited beside "
    "the road, wondering whether the silver compass would point toward home. "
)
VIETNAMESE = (
    "Trên cây cầu cũ, Mara nhìn dòng sông và nghe tiếng gió đi qua khu rừng. "
    "Cô tự hỏi chiếc la bàn bạc sẽ chỉ về ngôi nhà nào ở phía bên kia. "
)


def test_detects_extracted_english_and_vietnamese():
    assert detect_source_language(ENGLISH * 12).code == "en"
    assert detect_source_language(VIETNAMESE * 12).code == "vi"


def test_insufficient_and_mixed_text_are_not_claimed_as_single_language():
    assert detect_source_language("Mara Ilya").code == "und"
    mixed = detect_source_language(ENGLISH * 30 + VIETNAMESE * 30)
    assert mixed.code == "mul"
    assert mixed.warning == "source_language_mixed"


def test_declared_metadata_is_checked_against_content():
    result = detect_source_language(ENGLISH * 12, "vi-VN")
    assert result.code == "en"
    assert result.warning == "source_language_metadata_conflict"
