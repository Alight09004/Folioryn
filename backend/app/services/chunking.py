import re
from dataclasses import dataclass


@dataclass
class TextChunk:
    chapter: int
    chunk_index: int
    start: int
    end: int
    text: str


CHAPTER_PATTERN = re.compile(
    r"(?im)^[ \t]*(?:chapter|chương)\s+\d+[^\r\n]*"
)


def split_chapters(text: str) -> list[str]:
    matches = list(CHAPTER_PATTERN.finditer(text))

    if not matches:
        return [text] if text.strip() else []

    starts = [match.start() for match in matches]
    chapters = []

    if text[:starts[0]].strip():
        chapters.append(text[:starts[0]])

    for index, start in enumerate(starts):
        end = (
            starts[index + 1]
            if index + 1 < len(starts)
            else len(text)
        )
        chapters.append(text[start:end])

    return chapters


def chunk_text(
    text: str,
    chunk_size: int = 900,
    overlap: int = 120,
) -> list[TextChunk]:
    if chunk_size <= 0 or not 0 <= overlap < chunk_size:
        raise ValueError("Invalid chunk size or overlap")

    chunks = []
    chapters = split_chapters(text)

    for chapter_number, chapter_text in enumerate(chapters, start=1):
        start = 0
        chunk_index = 0

        while start < len(chapter_text):
            end = min(start + chunk_size, len(chapter_text))
            content = chapter_text[start:end]

            if content.strip():
                chunks.append(
                    TextChunk(
                        chapter=chapter_number,
                        chunk_index=chunk_index,
                        start=start,
                        end=end,
                        text=content,
                    )
                )
                chunk_index += 1

            if end == len(chapter_text):
                break

            start = end - overlap

    return chunks
