from app.services.document_quality import assess_text, classify_page_role, repeated_candidate
from app.services.document_warnings import classify_warning, summarize_warnings
from app.services.parsers.base import ParsedBlock


def test_replacement_garbage_loses_to_readable_text_without_length_bias():
    good = assess_text("The Caterpillar and Alice looked at each other.")
    bad = assess_text("�^#a7 !~ mmmm^ x-x �^#a7 " * 20, 95)
    assert good.score > bad.score


def test_candidate_agreement_and_warning_deduplication():
    assert repeated_candidate("CHAPTER III. The birds assembled on the bank.",
                              "CHAPTER III. The birds assembled on the bank")
    assert not repeated_candidate("Native prose on this page", "A different caption in the picture")
    groups = summarize_warnings(["unverified_image_page:8", "unverified_image_page:8",
        "unverified_image_page:9", "decorative_or_small_image_page:19"])
    group = next(group for group in groups if group["code"] == "unverified_image")
    assert (group["severity"], group["count"], group["pages"],
            group["blocks_publication"]) == ("integrity_blocked", 2, [8, 9], True)
    assert classify_warning("blank_page:8")["severity"] == "informational"


def test_page_role_does_not_turn_nontext_into_missing_prose():
    assert classify_page_role("blank", []) == "blank"
    assert classify_page_role("illustration", []) == "illustration"
    chapter = ParsedBlock("CHAPTER IV.\nTHE RABBIT SENDS IN A LITTLE BILL",
                          "paragraph", {"extraction_method": "native"})
    assert classify_page_role("native", [chapter]) == "chapter_title"
