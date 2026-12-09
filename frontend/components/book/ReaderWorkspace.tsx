"use client";

import { useEffect, useState } from "react";
import type { Chapter, ReaderHighlight, ReaderPage, UserPreferences } from "@/lib/types";
import { TARGET_LANGUAGE, chapterRole, sourceLocation } from "@/components/book/bookHelpers";

export type CitationBanner = {
  text: string;
  locator: Record<string, unknown> | null;
  chapter_id: string;
  unit_id: string;
  ordinal: number;
};

type ReaderWorkspaceProps = {
  bookTitle: string;
  bookLangLabel: string;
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
            {currentChapter?.structure_confidence === "unverified" && (
              <p className="small muted">Ranh giới phần này được suy ra từ văn bản và chưa được đối chiếu với bản gốc.</p>
            )}
            {citation && (
              <aside className="panel" aria-label="Verified source passage">
                <p className="eyebrow">Verified source passage</p>
                <blockquote className="reading-text">{citation.text}</blockquote>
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
              <div id="reading-content" className={`reader-pairs reader-font-${readerFontSize}`}>
                {reader.units.map(unit => {
                  const isHighlighted = Boolean(highlights[unit.unit_id]);
                  const isSelected = selectedUnitId === unit.unit_id;
                  return (
                    <div
                      key={unit.unit_id}
                      id={`unit-${unit.unit_id}`}
                      className={`reader-pair${readMode !== "parallel" ? " is-single" : ""}`}
                    >
                      {readMode !== "vietnamese" && (
                        <div className="reader-col">
                          <p
                            onClick={() => setSelectedUnitId(isSelected ? null : unit.unit_id)}
                            className={`reader-passage${isHighlighted || isSelected ? " is-highlighted-orig" : ""}`}
                          >
                            {unit.original}
                          </p>
                          {(isSelected || isHighlighted) && (
                            <div className="reader-unit-actions">
                              <button
                                type="button"
                                onClick={() => onAskAboutPassage(unit.original)}
                                className="reader-unit-btn is-primary"
                              >
                                Ask AI about this passage
                              </button>
                              <span className="reader-unit-sep" aria-hidden="true">|</span>
                              <button
                                type="button"
                                onClick={() => void onToggleHighlight(unit.unit_id)}
                                className="reader-unit-btn"
                              >
                                {isHighlighted ? "Remove highlight" : "Highlight"}
                              </button>
                            </div>
                          )}
                        </div>
                      )}
                      {readMode !== "original" && (
                        <div className="reader-col">
                          <p
                            onClick={() => setSelectedUnitId(isSelected ? null : unit.unit_id)}
                            className={`reader-passage${isHighlighted || isSelected ? " is-highlighted-vi" : ""}`}
                          >
                            {unit.translated || "— (Chưa có bản dịch)"}
                          </p>
                          {readMode === "vietnamese" && (isSelected || isHighlighted) && (
                            <div className="reader-unit-actions">
                              <button
                                type="button"
                                onClick={() => onAskAboutPassage(unit.translated || unit.original)}
                                className="reader-unit-btn is-primary"
                              >
                                Ask AI about this passage
                              </button>
                              <span className="reader-unit-sep" aria-hidden="true">|</span>
                              <button
                                type="button"
                                onClick={() => void onToggleHighlight(unit.unit_id)}
                                className="reader-unit-btn"
                              >
                                {isHighlighted ? "Remove highlight" : "Highlight"}
                              </button>
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}

            {reader && reader.total_units > 50 && (
              <div className="actions">
                <button className="button quiet compact" disabled={offset === 0} onClick={() => onChangeOffset(Math.max(0, offset - 50))}>
                  Previous passages
                </button>
                <span className="small muted">{offset + 1}–{Math.min(offset + 50, reader.total_units)} of {reader.total_units}</span>
                <button className="button quiet compact" disabled={offset + 50 >= reader.total_units} onClick={() => onChangeOffset(offset + 50)}>
                  Next passages
                </button>
              </div>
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
