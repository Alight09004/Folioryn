export type ReaderBlockKind = "heading" | "dialogue" | "paragraph";

export type ReaderBlock = {
  id: string;
  kind: ReaderBlockKind;
  text: string;
};

export type AlignedRow = {
  key: string;
  origBlocks: ReaderBlock[];
  transBlocks: ReaderBlock[];
};

export type UnitAlignment = {
  alignedBy: "paragraph" | "unit";
  rows: AlignedRow[];
};

const TERMINAL_RE = /[.?!…”"’':—]$/;
const ABBREV_END_RE = /\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|Mt|vs|etc|e\.g|i\.e|[A-Z])\.$/i;
const CONTINUATION_START_RE =
  /^[a-zàáảãạăắằẳẵặâấầẩẫậđèéẻẽẹêếềểễệìíỉĩịòóỏõọôốồổỗộơớờởỡợùúủũụưứừửữựỳýỷỹỵ,;)\]]/;
const DIALOGUE_START_RE = /^(?:[-–—]\s+|«\s*|"\s*|“\s*|「|『)/;
const GENERIC_SECTION_RE = /^(?:Section|Phần)\s+\d+$/i;

/** Merge erratic PDF line breaks into smooth paragraphs while keeping true paragraph, heading, and dialogue breaks. */
export function formatReaderParagraphs(raw: string): string[] {
  const cleaned = raw.replace(/\r\n/g, "\n").trim();
  if (!cleaned) return [];
  const lines = cleaned.split("\n");
  const paras: string[] = [];
  let buf = "";

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i].replace(/[ \t]{2,}/g, " ").trim();
    if (!line) {
      if (!buf) continue;
      let nextLine = "";
      for (let j = i + 1; j < lines.length; j += 1) {
        const candidate = lines[j].trim();
        if (candidate) {
          nextLine = candidate;
          break;
        }
      }
      if (
        nextLine &&
        !DIALOGUE_START_RE.test(nextLine) &&
        (ABBREV_END_RE.test(buf) || (!TERMINAL_RE.test(buf) && CONTINUATION_START_RE.test(nextLine)))
      ) {
        continue;
      }
      paras.push(buf);
      buf = "";
      continue;
    }

    if (!buf) {
      buf = line;
    } else if (
      !DIALOGUE_START_RE.test(line) &&
      (ABBREV_END_RE.test(buf) || !TERMINAL_RE.test(buf) || CONTINUATION_START_RE.test(line))
    ) {
      buf = buf.endsWith("-") ? `${buf.slice(0, -1)}${line}` : `${buf} ${line}`;
    } else {
      paras.push(buf);
      buf = line;
    }
  }
  if (buf) paras.push(buf);
  return paras.length > 0 ? paras : [cleaned];
}

export function classifyReaderBlockKind(text: string): ReaderBlockKind {
  const trimmed = text.trim();
  if (DIALOGUE_START_RE.test(trimmed)) return "dialogue";
  if (trimmed.length <= 72 && !/[.,;!?…:]$/.test(trimmed) && !trimmed.includes(". ")) {
    return "heading";
  }
  return "paragraph";
}

export function parseReaderBlocks(raw: string, idPrefix: string): ReaderBlock[] {
  return formatReaderParagraphs(raw).map((text, idx) => ({
    id: `${idPrefix}:${idx}`,
    kind: classifyReaderBlockKind(text),
    text,
  }));
}

/**
 * Shared alignment model for Original, Translated, and Parallel reading modes.
 * - When paragraph counts match in Parallel mode, pairs 1-to-1 by paragraph.
 * - When counts differ, keeps BOTH sides' intact block arrays inside one unit-level row
 *   instead of joining paragraphs with spaces.
 */
export function buildUnitAlignment(
  unitId: string,
  original: string,
  translated: string | null | undefined,
  readMode: "parallel" | "original" | "vietnamese",
): UnitAlignment {
  const origBlocks = readMode === "vietnamese" ? [] : parseReaderBlocks(original, `${unitId}:orig`);
  const transBlocks =
    readMode === "original"
      ? []
      : translated
      ? parseReaderBlocks(translated, `${unitId}:vi`)
      : [{ id: `${unitId}:vi:empty`, kind: "paragraph" as const, text: "— (Chưa có bản dịch)" }];

  if (readMode === "original") {
    return { alignedBy: "unit", rows: [{ key: `${unitId}:orig`, origBlocks, transBlocks: [] }] };
  }
  if (readMode === "vietnamese") {
    return { alignedBy: "unit", rows: [{ key: `${unitId}:vi`, origBlocks: [], transBlocks }] };
  }

  if (origBlocks.length > 0 && origBlocks.length === transBlocks.length) {
    return {
      alignedBy: "paragraph",
      rows: origBlocks.map((origBlock, idx) => ({
        key: `${unitId}-p${idx}`,
        origBlocks: [origBlock],
        transBlocks: [transBlocks[idx]],
      })),
    };
  }

  return {
    alignedBy: "unit",
    rows: [{ key: `${unitId}-unit`, origBlocks, transBlocks }],
  };
}

export function displayChapterHeading(
  chapterTitle: string | undefined,
  bookTitle: string,
  chapterCount: number,
): string {
  const title = (chapterTitle || "").trim();
  const cleanBook = (bookTitle || "").trim();
  if (!title) return cleanBook;
  if (GENERIC_SECTION_RE.test(title) && cleanBook) {
    return chapterCount <= 1 ? cleanBook : `${cleanBook} · ${title}`;
  }
  return title;
}
