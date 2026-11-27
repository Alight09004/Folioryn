import pytest
from app.services.chunking import chunk_text, split_chapters


def test_split_chapters():
    text = (
        "Chapter 1\nAlice found a letter.\n"
        "Chapter 2\nBob opened the door."
    )

    chapters = split_chapters(text)

    assert len(chapters) == 2
    assert "Alice" in chapters[0]
    assert "Bob" in chapters[1]


def test_small_text_produces_one_chunk():
    chunks = chunk_text("Hello Folioryn AI")

    assert len(chunks) == 1
    assert chunks[0].text == "Hello Folioryn AI"


def test_chunk_overlap():
    text = "A" * 1500
    chunks = chunk_text(text, chunk_size=900, overlap=120)

    assert len(chunks) == 2
    assert chunks[0].start == 0
    assert chunks[1].start == 780
    assert chunks[0].text[-120:] == chunks[1].text[:120]


def test_invalid_overlap():
    with pytest.raises(ValueError):
        chunk_text("Hello", chunk_size=100, overlap=100)
