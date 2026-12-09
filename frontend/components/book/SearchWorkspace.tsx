"use client";

import { FormEvent, ReactNode, useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import type { Chapter, SearchHit } from "@/lib/types";
import { TARGET_LANGUAGE } from "@/components/book/bookHelpers";

type SearchWorkspaceProps = {
  bookId: string;
  bookTitle: string;
  bookLangLabel: string;
  chaptersCount: number;
  chapters: Chapter[];
  error?: string | null;
  onOpenSource: (event: React.MouseEvent<HTMLAnchorElement>, hit: SearchHit) => Promise<void>;
  onError: (message: string) => void;
  onAskAboutPassage: (prompt: string) => void;
};

type TranslationRow = {
  unit_id: string;
  unit_ordinal: number;
  revision: number;
  translated_text: string;
};

type ScopeFilter = "semantic" | "exact";

function highlightText(text: string, term: string): ReactNode {
  const clean = term.trim();
  if (!clean) return text;
  const escaped = clean.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const regex = new RegExp(`(${escaped})`, "gi");
  const parts = text.split(regex);
  if (parts.length <= 1) return text;
  return parts.map((part, idx) =>
    idx % 2 === 1 ? (
      <mark key={idx} className="sr-mark">
        {part}
      </mark>
    ) : (
      part
    ),
  );
}

function hitChapterLabel(hit: SearchHit, chapters: Chapter[]): string {
  if (hit.chapter_id) {
    const ch = chapters.find((item) => item.id === hit.chapter_id);
    if (ch) return ch.title;
  }
  const loc = hit.source_locator;
  if (loc && typeof loc.chapter_title === "string" && loc.chapter_title.trim()) {
    return loc.chapter_title;
  }
  return hit.filename || "Đoạn trích";
}

function isChapterTranslated(chapterId: string | null, chapters: Chapter[]): boolean {
  if (!chapterId) return false;
  const ch = chapters.find((item) => item.id === chapterId);
  if (!ch) return false;
  return ch.translations?.some(
    (t) => t.target_language === TARGET_LANGUAGE && (t.status === "completed" || t.status === "ready"),
  );
}

export default function SearchWorkspace({
  bookId,
  bookTitle,
  bookLangLabel,
  chaptersCount,
  chapters,
  error,
  onOpenSource,
  onError,
  onAskAboutPassage,
}: SearchWorkspaceProps) {
  const [query, setQuery] = useState("");
  const [submittedQuery, setSubmittedQuery] = useState("");
  const [scope, setScope] = useState<ScopeFilter>("semantic");
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);

  // Cache fetched translations per chapter_id
  const [chapterTranslations, setChapterTranslations] = useState<Record<string, TranslationRow[]>>({});
  const [loadingTrans, setLoadingTrans] = useState(false);

  async function search(event: FormEvent) {
    event.preventDefault();
    const clean = query.trim();
    if (clean.length < 2) return;
    setBusy(true);
    onError("");
    try {
      const result = await api<{ results: SearchHit[] }>(
        `/books/search?q=${encodeURIComponent(clean)}&book_id=${bookId}&limit=10`,
      );
      setHits(result.results);
      setSubmittedQuery(clean);
      setSelectedIdx(0);
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : "Tìm kiếm thất bại.");
    } finally {
      setBusy(false);
    }
  }

  const visibleHits = useMemo(() => {
    if (scope === "exact" && submittedQuery) {
      const needle = submittedQuery.toLowerCase();
      return hits.filter((hit) => hit.text.toLowerCase().includes(needle));
    }
    return hits;
  }, [hits, scope, submittedQuery]);

  const safeIdx = Math.min(selectedIdx, Math.max(0, visibleHits.length - 1));
  const selectedHit = visibleHits[safeIdx] || null;

  const uniqueChapters = useMemo(() => {
    const ids = new Set(visibleHits.map((h) => h.chapter_id || h.filename));
    return ids.size;
  }, [visibleHits]);

  // Fetch Vietnamese translations for the selected hit's chapter if not cached
  useEffect(() => {
    const chapterId = selectedHit?.chapter_id;
    if (!chapterId || chapterTranslations[chapterId]) return;
    let active = true;
    setLoadingTrans(true);
    api<TranslationRow[]>(
      `/translation/books/${bookId}/chapters/${chapterId}/translations?target_language=${encodeURIComponent(TARGET_LANGUAGE)}`,
    )
      .then((rows) => {
        if (!active) return;
        setChapterTranslations((prev) => ({ ...prev, [chapterId]: rows || [] }));
      })
      .catch(() => {
        if (!active) return;
        setChapterTranslations((prev) => ({ ...prev, [chapterId]: [] }));
      })
      .finally(() => {
        if (active) setLoadingTrans(false);
      });
    return () => {
      active = false;
    };
  }, [bookId, selectedHit?.chapter_id, chapterTranslations]);

  const selectedTranslationText = useMemo(() => {
    if (!selectedHit?.chapter_id) return null;
    const rows = chapterTranslations[selectedHit.chapter_id];
    if (!rows || rows.length === 0) return null;

    // Pick latest revision per unit_id
    const latestByUnit = new Map<string, TranslationRow>();
    for (const row of rows) {
      const existing = latestByUnit.get(row.unit_id);
      if (!existing || row.revision > existing.revision) {
        latestByUnit.set(row.unit_id, row);
      }
    }

    const unitIds = selectedHit.source_unit_ids || [];
    const matchedTexts = unitIds
      .map((id) => latestByUnit.get(id)?.translated_text)
      .filter((txt): txt is string => Boolean(txt && txt.trim()));

    if (matchedTexts.length > 0) {
      return matchedTexts.join("\n\n");
    }
    return null;
  }, [selectedHit, chapterTranslations]);

  async function copyCitation() {
    if (!selectedHit) return;
    const chapterTitle = hitChapterLabel(selectedHit, chapters);
    const payload = `"${selectedHit.text.trim()}"\n— ${bookTitle} (${chapterTitle})`;
    try {
      await navigator.clipboard.writeText(payload);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      onError("Không thể sao chép vào clipboard.");
    }
  }

  return (
    <section className="sr-shell">
      <header className="sr-topbar">
        <div className="sr-topbar-title">
          <h1>Tìm kiếm trong sách</h1>
          <span className="sr-subtitle">
            {bookTitle} · {chaptersCount} chương đã lập chỉ mục
          </span>
        </div>
        <button
          type="button"
          className="button"
          onClick={() => {
            if (selectedHit) {
              onAskAboutPassage(
                `Dựa trên từ khóa "${submittedQuery || query.trim()}" và đoạn trích sau, hãy giải thích ngữ cảnh:\n\n"${selectedHit.text.trim().slice(0, 400)}"`,
              );
            } else if (submittedQuery || query.trim()) {
              onAskAboutPassage(
                `Hãy tìm và giải thích những chi tiết liên quan đến "${submittedQuery || query.trim()}" trong sách.`,
              );
            } else {
              onAskAboutPassage("");
            }
          }}
        >
          Hỏi AI về kết quả
        </button>
      </header>

      <div className="sr-content">
        {error && (
          <p className="status error" role="alert">
            {error}
          </p>
        )}

        {/* Search Input & Scope Filters */}
        <div className="sr-controls">
          <form className="sr-search-row" onSubmit={search}>
            <label className="sr-only" htmlFor="search-query">
              Tìm kiếm nội dung trong sách
            </label>
            <input
              id="search-query"
              type="search"
              className="sr-search-input"
              minLength={2}
              required
              placeholder="Nhập từ khóa, tên nhân vật, hoặc ý tưởng cần tìm..."
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
            <button type="submit" className="button" disabled={busy}>
              {busy ? "Đang tìm..." : "Tìm kiếm"}
            </button>
          </form>

          {submittedQuery && (
            <div className="sr-filter-row">
              <div className="sr-pills" role="tablist" aria-label="Chế độ lọc kết quả">
                <button
                  type="button"
                  role="tab"
                  aria-selected={scope === "semantic"}
                  className={`sr-pill ${scope === "semantic" ? "active" : ""}`}
                  onClick={() => {
                    setScope("semantic");
                    setSelectedIdx(0);
                  }}
                >
                  Tất cả (ngữ nghĩa)
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={scope === "exact"}
                  className={`sr-pill ${scope === "exact" ? "active" : ""}`}
                  onClick={() => {
                    setScope("exact");
                    setSelectedIdx(0);
                  }}
                >
                  Khớp chính xác từ khóa
                </button>
              </div>
              <span className="sr-count">
                {visibleHits.length} kết quả trên {uniqueChapters} chương
              </span>
            </div>
          )}
        </div>

        {/* Empty / Initial States */}
        {!submittedQuery && !busy ? (
          <div className="sr-empty-box">
            <strong>Tìm nhanh mọi chi tiết trong {bookTitle}</strong>
            <p>
              Nhập tên nhân vật, khái niệm hoặc câu thoại bất kỳ. Hệ thống sẽ tìm kiếm ngữ nghĩa
              trên toàn bộ sách và hiển thị bản gốc kèm bản dịch tiếng Việt tương ứng.
            </p>
          </div>
        ) : submittedQuery && !busy && visibleHits.length === 0 ? (
          <div className="sr-empty-box">
            <strong>Không tìm thấy đoạn trích phù hợp</strong>
            <p>
              {scope === "exact"
                ? `Không có đoạn nào chứa chính xác "${submittedQuery}". Bạn có thể chuyển sang tab "Tất cả (ngữ nghĩa)".`
                : `Chưa tìm thấy đoạn nào liên quan đến "${submittedQuery}". Hãy thử từ khóa khác ngắn gọn hơn.`}
            </p>
          </div>
        ) : (
          visibleHits.length > 0 && (
            <div className="sr-split">
              {/* Left Column: Search Result Cards */}
              <div className="sr-list" role="listbox" aria-label="Danh sách kết quả">
                {visibleHits.map((hit, index) => {
                  const isSelected = index === safeIdx;
                  const chLabel = hitChapterLabel(hit, chapters);
                  const hasTrans =
                    isChapterTranslated(hit.chapter_id, chapters) ||
                    Boolean(hit.chapter_id && chapterTranslations[hit.chapter_id]?.length);
                  return (
                    <button
                      key={`${hit.book_id}-${hit.chapter_id || "none"}-${index}`}
                      type="button"
                      role="option"
                      aria-selected={isSelected}
                      className={`sr-card ${isSelected ? "is-selected" : ""}`}
                      onClick={() => setSelectedIdx(index)}
                    >
                      <div className="sr-card-head">
                        <span className="sr-card-chapter">{chLabel}</span>
                        <span className={`sr-badge ${hasTrans ? "is-success" : "is-neutral"}`}>
                          {hasTrans ? "Đã dịch" : "Bản gốc"}
                        </span>
                      </div>
                      <p className="sr-card-snippet">
                        {highlightText(hit.text, submittedQuery)}
                      </p>
                    </button>
                  );
                })}
              </div>

              {/* Right Column: Live Bilingual Passage Preview */}
              {selectedHit && (
                <aside className="sr-preview" aria-label="Xem trước đoạn trích">
                  <div className="sr-preview-head">
                    <div>
                      <h2>{hitChapterLabel(selectedHit, chapters)}</h2>
                      <p className="sr-preview-meta">
                        Độ liên quan {Math.round(selectedHit.score * 100)}%
                        {selectedHit.source_unit_ids?.length
                          ? ` · ${selectedHit.source_unit_ids.length} đoạn văn`
                          : ""}
                      </p>
                    </div>
                    <a
                      href="#reader"
                      className="sr-open-link"
                      onClick={(event) => void onOpenSource(event, selectedHit)}
                    >
                      Mở trong Reader →
                    </a>
                  </div>

                  <div className="sr-preview-body">
                    <div className="sr-preview-block">
                      <span className="sr-preview-label">Bản gốc · {bookLangLabel}</span>
                      <p className="sr-preview-orig">
                        {highlightText(selectedHit.text, submittedQuery)}
                      </p>
                    </div>

                    <div className="sr-preview-block">
                      <span
                        className={`sr-preview-label ${selectedTranslationText ? "is-success" : ""}`}
                      >
                        {selectedTranslationText
                          ? "Tiếng Việt · Đã đồng bộ thuật ngữ"
                          : "Tiếng Việt"}
                      </span>
                      {loadingTrans && !selectedTranslationText ? (
                        <p className="sr-preview-muted">Đang kiểm tra bản dịch tiếng Việt…</p>
                      ) : selectedTranslationText ? (
                        <p className="sr-preview-vi">{selectedTranslationText}</p>
                      ) : (
                        <p className="sr-preview-muted">
                          Chương này chưa có bản dịch tiếng Việt cho đoạn trích này. Bạn có thể mở
                          tab Dịch thuật để dịch chương.
                        </p>
                      )}
                    </div>
                  </div>

                  <div className="sr-preview-foot">
                    <button
                      type="button"
                      className="button"
                      onClick={() =>
                        onAskAboutPassage(
                          `Giải thích ý nghĩa và ngữ cảnh của đoạn trích sau:\n\n"${selectedHit.text.trim().slice(0, 400)}"`,
                        )
                      }
                    >
                      Hỏi AI về đoạn trích
                    </button>
                    <button
                      type="button"
                      className="button quiet"
                      onClick={() => void copyCitation()}
                    >
                      {copied ? "Đã sao chép" : "Sao chép trích dẫn"}
                    </button>
                  </div>
                </aside>
              )}
            </div>
          )
        )}
      </div>
    </section>
  );
}
