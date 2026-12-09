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
    r"(?im)^[ \t]*(?:"
    r"(?:chapter|chương)\s+\d+[^\r\n]*"
    r"|第[一二三四五六七八九十百千0-9０-９]+[章話節回巻部編][^\r\n]*"
    r"|(?:序章|終章|プロローグ|エピローグ)[^\r\n]*"
    r"|제\s*\d+\s*[장화편부][^\r\n]*"
    r"|(?:프롤로그|에필로그)[^\r\n]*"
    r")"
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
