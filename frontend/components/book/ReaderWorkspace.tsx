"use client";

import { FormEvent, ReactNode, useEffect, useMemo, useRef, useState } from "react";
import type { Chapter, ReaderHighlight, ReaderPage, UserPreferences } from "@/lib/types";
import { TARGET_LANGUAGE, bcp47Lang, chapterRole, sourceLocation } from "@/components/book/bookHelpers";

type WordMarkStyle = "yellow" | "green" | "pink" | "underline";
type WordMark = { id: string; text: string; style: WordMarkStyle };

const TERMINAL_RE = /[.?!…”"’':—]$/;
const ABBREV_END_RE = /\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|Mt|vs|etc|e\.g|i\.e|[A-Z])\.$/i;
const CONTINUATION_START_RE = /^[a-zàáảãạăắằẳẵặâấầẩẫậđèéẻẽẹêếềểễệìíỉĩịòóỏõọôốồổỗộơớờởỡợùúủũụưứừửữựỳýỷỹỵ,;)\]]/;

/** Merge erratic PDF line breaks into smooth, readable paragraphs while keeping true breaks. */
function formatReaderParagraphs(raw: string): string[] {
  const cleaned = raw.replace(/\r\n/g, "\n").trim();
  if (!cleaned) return [];
  const lines = cleaned.split("\n");
  const paras: string[] = [];
  let buf = "";

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i].replace(/[ \t]{2,}/g, " ").trim();
    if (!line) {
      if (!buf) continue;
      // Look ahead: if next non-empty line clearly continues an unfinished sentence or follows an abbreviation (Mr., Dr.), keep merging!
      let nextLine = "";
      for (let j = i + 1; j < lines.length; j += 1) {
        const candidate = lines[j].trim();
        if (candidate) {
          nextLine = candidate;
          break;
        }
      }
      if (nextLine && (ABBREV_END_RE.test(buf) || (!TERMINAL_RE.test(buf) && CONTINUATION_START_RE.test(nextLine)))) {
        continue;
      }
      paras.push(buf);
      buf = "";
      continue;
    }

    if (!buf) {
      buf = line;
    } else if (ABBREV_END_RE.test(buf) || !TERMINAL_RE.test(buf) || CONTINUATION_START_RE.test(line)) {
      buf = buf.endsWith("-") ? `${buf.slice(0, -1)}${line}` : `${buf} ${line}`;
    } else {
      paras.push(buf);
      buf = line;
    }
  }
  if (buf) paras.push(buf);
  return paras.length > 0 ? paras : [cleaned];
}

function renderMarkedText(text: string, marks: WordMark[]): ReactNode {
  if (!marks.length) return text;
  const uniqueTerms = Array.from(new Set(marks.map(m => m.text).filter(t => t.length >= 2)))
    .sort((a, b) => b.length - a.length);
  if (!uniqueTerms.length) return text;

  const escaped = uniqueTerms.map(t => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const regex = new RegExp(`(${escaped.join("|")})`, "gi");
  const parts = text.split(regex);
  if (parts.length <= 1) return text;

  return parts.map((part, idx) => {
    const matched = marks.find(m => m.text.toLowerCase() === part.toLowerCase());
    if (!matched) return part;
    if (matched.style === "underline") {
      return (
        <span key={idx} className="reader-word-ul">
          {part}
        </span>
      );
    }
    return (
      <mark key={idx} className={`reader-word-hl is-${matched.style}`}>
        {part}
      </mark>
    );
  });
}

export type CitationBanner = {
  text: string;
  locator: Record<string, unknown> | null;
  chapter_id: string;
  unit_id: string;
  ordinal: number;
  evidence_text?: string;
  precision?: "span" | "sentence" | "page";
};

type ReaderWorkspaceProps = {
  bookTitle: string;
  bookLangLabel: string;
  sourceLanguage?: string | null;
  chapters: Chapter[];
  chapterId: string;
  reader: ReaderPage | null;
  offset: number;
  error: string;
  citation: CitationBanner | null;
  highlights: Record<string, ReaderHighlight>;
  preferences?: UserPreferences;
  focusMode: boolean;
  onToggleFocus: () => void;
  onSelectChapter: (chapterId: string) => void;
  onChangeOffset: (nextOffset: number) => void;
  onToggleHighlight: (unitId: string) => Promise<void>;
  onAskAboutPassage: (text: string) => void;
};

export default function ReaderWorkspace({
  bookTitle,
  bookLangLabel,
  sourceLanguage,
  chapters,
  chapterId,
  reader,
  offset,
  error,
  citation,
  highlights,
  preferences,
  focusMode,
  onToggleFocus,
  onSelectChapter,
  onChangeOffset,
  onToggleHighlight,
  onAskAboutPassage,
}: ReaderWorkspaceProps) {
  const [readMode, setReadMode] = useState<"original" | "vietnamese" | "parallel">(preferences?.reader_layout || "parallel");
  const [readerTheme, setReaderTheme] = useState<"light" | "sepia" | "dark">(preferences?.reader_theme || "light");
  const [readerFontSize, setReaderFontSize] = useState<"sm" | "md" | "lg">(preferences?.reader_font_size || "md");
  const [prefsApplied, setPrefsApplied] = useState(false);

  useEffect(() => {
    if (prefsApplied || !preferences) return;
    if (preferences.reader_layout) setReadMode(preferences.reader_layout);
    if (preferences.reader_theme) setReaderTheme(preferences.reader_theme);
    if (preferences.reader_font_size) setReaderFontSize(preferences.reader_font_size);
    setPrefsApplied(true);
  }, [preferences, prefsApplied]);
  const [showToc, setShowToc] = useState(true);
  const [selectedUnitId, setSelectedUnitId] = useState<string | null>(null);
  const [wordMarks, setWordMarks] = useState<WordMark[]>([]);
  const [floatBar, setFloatBar] = useState<{ text: string; top: number; left: number } | null>(null);
  const [jumpInput, setJumpInput] = useState("");
  const readingRef = useRef<HTMLDivElement | null>(null);

  const marksKey = chapterId ? `folioryn_reader_marks_${chapterId}` : "";

  useEffect(() => {
    if (!marksKey || typeof window === "undefined") {
      setWordMarks([]);
      return;
    }
    try {
      const raw = window.localStorage.getItem(marksKey);
      setWordMarks(raw ? (JSON.parse(raw) as WordMark[]) : []);
    } catch {
      setWordMarks([]);
    }
    setFloatBar(null);
  }, [marksKey]);

  function persistMarks(next: WordMark[]) {
    setWordMarks(next);
    if (!marksKey || typeof window === "undefined") return;
    try {
      window.localStorage.setItem(marksKey, JSON.stringify(next));
    } catch {
      // Ignore storage quota errors
    }
  }

  function applyWordMark(style: WordMarkStyle) {
    if (!floatBar) return;
    const phrase = floatBar.text.trim();
    if (phrase.length < 2) return;
    const filtered = wordMarks.filter(m => m.text.toLowerCase() !== phrase.toLowerCase());
    persistMarks([...filtered, { id: `${Date.now()}`, text: phrase, style }]);
    window.getSelection()?.removeAllRanges();
    setFloatBar(null);
  }

  function removeWordMark() {
    if (!floatBar) return;
    const phrase = floatBar.text.trim().toLowerCase();
    persistMarks(wordMarks.filter(m => m.text.toLowerCase() !== phrase));
    window.getSelection()?.removeAllRanges();
    setFloatBar(null);
  }

  function handleTextSelection() {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !readingRef.current) {
      setFloatBar(null);
      return;
    }
    const text = sel.toString().replace(/\s+/g, " ").trim();
    if (text.length < 2 || text.length > 160) {
      setFloatBar(null);
      return;
    }
    const range = sel.getRangeAt(0);
    if (!readingRef.current.contains(range.commonAncestorContainer)) {
      setFloatBar(null);
      return;
    }
    const rect = range.getBoundingClientRect();
    setFloatBar({
      text,
      top: Math.max(12, rect.top - 48),
      left: Math.min(window.innerWidth - 150, Math.max(120, rect.left + rect.width / 2)),
    });
  }

  const pageSize = reader?.limit || 50;
  const totalPages = reader ? Math.max(1, Math.ceil(reader.total_units / pageSize)) : 1;
  const currentPage = Math.floor(offset / pageSize) + 1;

  useEffect(() => {
    setJumpInput(String(currentPage));
  }, [currentPage]);

  const pageNumbers = useMemo(() => {
    if (totalPages <= 1) return [1];
    const set = new Set<number>([1, totalPages, currentPage]);
    if (currentPage > 1) set.add(currentPage - 1);
    if (currentPage < totalPages) set.add(currentPage + 1);
    return Array.from(set).sort((a, b) => a - b);
  }, [currentPage, totalPages]);

  function goToPage(page: number) {
    const clamped = Math.min(totalPages, Math.max(1, page));
    setFloatBar(null);
    onChangeOffset((clamped - 1) * pageSize);
  }

  function handleJumpSubmit(event: FormEvent) {
    event.preventDefault();
    const parsed = Number.parseInt(jumpInput, 10);
    if (!Number.isNaN(parsed)) goToPage(parsed);
  }

  const currentChapterIndex = chapters.findIndex(c => c.id === chapterId);
  const currentChapter = currentChapterIndex >= 0 ? chapters[currentChapterIndex] : null;
  const prevChapter = currentChapterIndex > 0 ? chapters[currentChapterIndex - 1] : null;
  const nextChapter = currentChapterIndex >= 0 && currentChapterIndex < chapters.length - 1 ? chapters[currentChapterIndex + 1] : null;
  const translatedChaptersCount = chapters.filter(c =>
    c.translations?.some(t => t.target_language === TARGET_LANGUAGE && t.status === "complete"),
  ).length;
  const isChapterTranslated = currentChapter?.translations?.find(t => t.target_language === TARGET_LANGUAGE)?.status === "complete";

  function adjustFont(delta: number) {
    setReaderFontSize(current => {
      if (delta > 0) return current === "sm" ? "md" : "lg";
      return current === "lg" ? "md" : "sm";
    });
  }

  function switchChapter(nextId: string) {
    setSelectedUnitId(null);
    onSelectChapter(nextId);
  }

  return (
    <div id="reader-shell" className={`reader-shell theme-${readerTheme}`}>
      {/* Reader Top Controls */}
      <header className="reader-topbar">
        <div className="reader-topbar-left">
          <button
            type="button"
            onClick={() => setShowToc(v => !v)}
            aria-label="Toggle Table of Contents"
            aria-expanded={showToc && !focusMode}
            className="reader-ctrl-btn"
          >
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <line x1="8" y1="6" x2="21" y2="6" />
              <line x1="8" y1="12" x2="21" y2="12" />
              <line x1="8" y1="18" x2="21" y2="18" />
              <line x1="3" y1="6" x2="3.01" y2="6" />
              <line x1="3" y1="12" x2="3.01" y2="12" />
              <line x1="3" y1="18" x2="3.01" y2="18" />
            </svg>
            <span>Contents</span>
          </button>
          <div className="reader-chapter-meta">
            <div className="reader-chapter-title-row">
              <p>
                {currentChapter
                  ? (currentChapter.title.startsWith("Section ") ? `Phần ${currentChapter.ordinal}` : currentChapter.title)
                  : bookTitle}
              </p>
              <span className={`lib-status-pill ${isChapterTranslated ? "is-success" : "is-subtle"}`}>
                {isChapterTranslated ? "Translated" : "Original only"}
              </span>
            </div>
            <p className="reader-chapter-sub">
              {reader ? `${offset + 1}–${Math.min(offset + 50, reader.total_units)} / ${reader.total_units} đoạn` : bookTitle}
              {currentChapterIndex >= 0 ? ` · Chương ${currentChapterIndex + 1}/${chapters.length}` : ""}
            </p>
          </div>
        </div>

        {/* Three Reading Modes */}
        <div role="tablist" aria-label="Reading mode" className="lib-view-switch">
          {(["original", "vietnamese", "parallel"] as const).map(mode => (
            <button
              key={mode}
              type="button"
              role="tab"
              aria-selected={readMode === mode}
              onClick={() => setReadMode(mode)}
              className={`lib-view-btn${readMode === mode ? " is-active" : ""}`}
            >
              <span>{mode === "original" ? "Original" : mode === "vietnamese" ? "Tiếng Việt" : "Parallel"}</span>
            </button>
          ))}
        </div>

        {/* Typography, Theme, Focus Mode */}
        <div className="reader-topbar-right">
          <div className="reader-seg-group">
            <button type="button" onClick={() => adjustFont(-1)} aria-label="Decrease font size" className="reader-seg-btn">
              A-
            </button>
            <span className="reader-seg-sep" aria-hidden="true" />
            <button type="button" onClick={() => adjustFont(1)} aria-label="Increase font size" className="reader-seg-btn">
              A+
            </button>
          </div>

          <div className="reader-seg-group" role="group" aria-label="Reading theme">
            {(["light", "sepia", "dark"] as const).map(theme => (
              <button
                key={theme}
                type="button"
                onClick={() => setReaderTheme(theme)}
                className={`reader-theme-btn${readerTheme === theme ? " is-active" : ""}`}
              >
                {theme === "light" ? "Light" : theme === "sepia" ? "Sepia" : "Dark"}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={onToggleFocus}
            aria-pressed={focusMode}
            className={`reader-ctrl-btn${focusMode ? " is-active" : ""}`}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <path d="M8 3H5a2 2 0 0 0-2 2v3m18 0V5a2 2 0 0 0-2-2h-3m0 18h3a2 2 0 0 0 2-2v-3M3 16v3a2 2 0 0 0 2 2h3" />
            </svg>
            <span>{focusMode ? "Exit Focus" : "Focus"}</span>
          </button>
        </div>
      </header>

      <div className="reader-body">
        {/* Collapsible Table of Contents */}
        {showToc && !focusMode && (
          <aside id="toc-drawer" aria-label="Table of contents" className="reader-toc">
            <span className="reader-toc-heading">
              Chapters · {translatedChaptersCount} of {chapters.length} translated
            </span>
            <nav className="reader-toc-list">
              {chapters.map(chapter => {
                const st = chapter.translations?.find(t => t.target_language === TARGET_LANGUAGE)?.status;
                const dotClass = st === "complete" ? "is-success" : st === "running" || st === "paused" ? "is-warning" : "is-none";
                const label = chapterRole(chapter.document_role)
                  ? `${chapterRole(chapter.document_role)} · ${chapter.title}`
                  : chapter.title.startsWith("Section ")
                  ? `Phần ${chapter.ordinal}`
                  : `${chapter.ordinal}. ${chapter.title}`;
                const active = chapter.id === chapterId;
                return (
                  <button
                    key={chapter.id}
                    type="button"
                    onClick={() => switchChapter(chapter.id)}
                    aria-current={active ? "page" : undefined}
                    className={`reader-toc-item${active ? " is-active" : ""}`}
                  >
                    <span className="reader-toc-title">{label}</span>
                    <span className={`reader-toc-dot ${dotClass}`} title={st === "complete" ? "Đã dịch" : st ? "Đang dịch" : "Bản gốc"} />
                  </button>
                );
              })}
            </nav>
          </aside>
        )}

        {/* Main Reading Area */}
        <main className="reader-main">
          <div className="reader-main-inner">
            {error && <p className="status error" role="alert">{error}</p>}
            {citation && (
              <aside className="panel" aria-label="Verified source passage">
                <p className="eyebrow">
                  {citation.precision === "span" || citation.precision === "sentence"
                    ? "Verified evidence span"
                    : "Verified source passage"}
                </p>
                <blockquote className="reading-text">
                  <mark className="chat-evidence-mark">{citation.evidence_text || citation.text}</mark>
                </blockquote>
                <p className="small muted" style={{ marginBottom: 0 }}>{sourceLocation(citation.locator)}</p>
              </aside>
            )}

            {/* Subtle Chapter Header */}
            <div className={`reader-chapter-head${readMode !== "parallel" ? " is-single" : ""}`}>
              {readMode !== "vietnamese" && (
                <div>
                  <span className="reader-col-label">{bookLangLabel} · Original</span>
                  <h1>{currentChapter?.title || bookTitle}</h1>
                </div>
              )}
              {readMode !== "original" && (
                <div>
                  <span className="reader-col-label is-vi">Tiếng Việt · Translated</span>
                  <h1>{currentChapter?.title || bookTitle}</h1>
                </div>
              )}
            </div>

            {/* Aligned Bilingual Passage Rows */}
            {reader && (
              <div
                id="reading-content"
                ref={readingRef}
                onMouseUp={handleTextSelection}
                onKeyUp={handleTextSelection}
                className={`reader-pairs reader-font-${readerFontSize}`}
              >
                {reader.units.map(unit => {
                  const isCitedUnit = Boolean(
                    citation &&
                      (citation.unit_id === unit.unit_id ||
                        (citation.evidence_text && unit.original.includes(citation.evidence_text))),
                  );
                  const isHighlighted = Boolean(highlights[unit.unit_id]) || isCitedUnit;
                  const isSelected = selectedUnitId === unit.unit_id;
                  const rawOrigParas = formatReaderParagraphs(unit.original);
                  const rawTransParas = unit.translated
                    ? formatReaderParagraphs(unit.translated)
                    : ["— (Chưa có bản dịch)"];
                  // In parallel mode, only split into sub-rows when both sides have matching paragraph counts;
                  // otherwise keep the unit as one paired row so left and right never drift out of alignment.
                  const canAlignSubRows =
                    readMode !== "parallel" || rawOrigParas.length === rawTransParas.length;
                  const origParas = canAlignSubRows ? rawOrigParas : [rawOrigParas.join(" ")];
                  const transParas = canAlignSubRows ? rawTransParas : [rawTransParas.join(" ")];
                  const rowCount =
                    readMode === "parallel"
                      ? origParas.length
                      : readMode === "original"
                      ? origParas.length
                      : transParas.length;

                  const handleParaClick = () => {
                    const sel = window.getSelection();
                    if (sel && !sel.isCollapsed) return;
                    setSelectedUnitId(isSelected ? null : unit.unit_id);
                  };

                  return (
                    <div
                      key={unit.unit_id}
                      id={`unit-${unit.unit_id}`}
                      className="reader-unit-block"
                    >
                      {Array.from({ length: rowCount }).map((_, pIdx) => {
                        const origText = origParas[pIdx] || "";
                        const transText = transParas[pIdx] || "";
                        return (
                          <div
                            key={`${unit.unit_id}-${pIdx}`}
                            className={`reader-pair${readMode !== "parallel" ? " is-single" : ""}`}
                          >
                            {readMode !== "vietnamese" && (
                              <div className="reader-col">
                                {origText && (
                                  <p
                                    lang={bcp47Lang(sourceLanguage)}
                                    onClick={handleParaClick}
                                    className={`reader-passage${isHighlighted || isSelected ? " is-highlighted-orig" : ""}`}
                                  >
                                    {renderMarkedText(origText, wordMarks)}
                                  </p>
                                )}
                              </div>
                            )}
                            {readMode !== "original" && (
                              <div className="reader-col">
                                {transText && (
                                  <p
                                    onClick={handleParaClick}
                                    className={`reader-passage${isHighlighted || isSelected ? " is-highlighted-vi" : ""}`}
                                  >
                                    {renderMarkedText(transText, wordMarks)}
                                  </p>
                                )}
                              </div>
                            )}
                          </div>
                        );
                      })}

                      {(isSelected || isHighlighted) && (
                        <div className="reader-unit-actions">
                          <button
                            type="button"
                            onClick={() =>
                              onAskAboutPassage(
                                readMode === "vietnamese" ? unit.translated || unit.original : unit.original,
                              )
                            }
                            className="reader-unit-btn is-primary"
                          >
                            Hỏi AI về đoạn này
                          </button>
                          <span className="reader-unit-sep" aria-hidden="true">|</span>
                          <button
                            type="button"
                            onClick={() => void onToggleHighlight(unit.unit_id)}
                            className="reader-unit-btn"
                          >
                            {isHighlighted ? "Bỏ đánh dấu đoạn" : "Đánh dấu đoạn"}
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}

            {/* Floating Mini-Toolbar for Word/Phrase Highlight & Underline */}
            {floatBar && (
              <div
                className="reader-float-tools"
                role="toolbar"
                aria-label="Công cụ đánh dấu từ"
                style={{ top: floatBar.top, left: floatBar.left }}
                onMouseDown={e => e.preventDefault()}
              >
                <button
                  type="button"
                  title="Tô vàng"
                  aria-label="Tô vàng"
                  className="reader-tool-dot is-yellow"
                  onClick={() => applyWordMark("yellow")}
                />
                <button
                  type="button"
                  title="Tô xanh"
                  aria-label="Tô xanh"
                  className="reader-tool-dot is-green"
                  onClick={() => applyWordMark("green")}
                />
                <button
                  type="button"
                  title="Tô hồng"
                  aria-label="Tô hồng"
                  className="reader-tool-dot is-pink"
                  onClick={() => applyWordMark("pink")}
                />
                <span className="reader-tool-sep" aria-hidden="true" />
                <button
                  type="button"
                  title="Gạch chân"
                  aria-label="Gạch chân"
                  className="reader-tool-btn is-ul"
                  onClick={() => applyWordMark("underline")}
                >
                  U
                </button>
                <button
                  type="button"
                  title="Hỏi AI"
                  className="reader-tool-btn"
                  onClick={() => {
                    const text = floatBar.text;
                    setFloatBar(null);
                    onAskAboutPassage(text);
                  }}
                >
                  Hỏi AI
                </button>
                {wordMarks.some(m => m.text.toLowerCase() === floatBar.text.toLowerCase()) && (
                  <button
                    type="button"
                    title="Xóa đánh dấu"
                    className="reader-tool-btn is-clear"
                    onClick={removeWordMark}
                  >
                    Xóa
                  </button>
                )}
              </div>
            )}

            {/* Book-style Page Pager: < 1 2 [ jump ] ... N > */}
            {reader && totalPages > 1 && (
              <nav className="reader-pager" aria-label="Phân trang đoạn đọc">
                <button
                  type="button"
                  className="reader-pager-btn"
                  disabled={currentPage <= 1}
                  onClick={() => goToPage(currentPage - 1)}
                  aria-label="Trang trước"
                >
                  &lt;
                </button>

                {pageNumbers.map((num, idx) => {
                  const prev = pageNumbers[idx - 1];
                  const showGap = prev !== undefined && num - prev > 1;
                  return (
                    <span key={num} className="reader-pager-group">
                      {showGap && <span className="reader-pager-dots">…</span>}
                      <button
                        type="button"
                        className={`reader-pager-btn${num === currentPage ? " is-active" : ""}`}
                        onClick={() => goToPage(num)}
                      >
                        {num}
                      </button>
                    </span>
                  );
                })}

                <form onSubmit={handleJumpSubmit} className="reader-pager-jump">
                  <input
                    type="number"
                    min={1}
                    max={totalPages}
                    value={jumpInput}
                    onChange={e => setJumpInput(e.target.value)}
                    aria-label="Nhảy tới trang"
                    className="reader-pager-input"
                  />
                  <span>/ {totalPages}</span>
                </form>

                <button
                  type="button"
                  className="reader-pager-btn"
                  disabled={currentPage >= totalPages}
                  onClick={() => goToPage(currentPage + 1)}
                  aria-label="Trang sau"
                >
                  &gt;
                </button>
              </nav>
            )}

            {/* Chapter Footer Navigation */}
            <footer className="reader-footer">
              <button
                type="button"
                disabled={!prevChapter}
                onClick={() => { if (prevChapter) switchChapter(prevChapter.id); }}
                className="button secondary compact"
              >
                <span aria-hidden="true">←</span>
                <span>{prevChapter ? prevChapter.title : "Đầu sách"}</span>
              </button>
              <button
                type="button"
                disabled={!nextChapter}
                onClick={() => { if (nextChapter) switchChapter(nextChapter.id); }}
                className="button compact"
              >
                <span>{nextChapter ? nextChapter.title : "Cuối sách"}</span>
                <span aria-hidden="true">→</span>
              </button>
            </footer>
          </div>
        </main>
      </div>
    </div>
  );
}
