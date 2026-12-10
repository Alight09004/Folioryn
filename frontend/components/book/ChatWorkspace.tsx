"use client";

import { FormEvent, KeyboardEvent, useEffect, useRef, useState } from "react";
import type { Book, SearchHit } from "@/lib/types";
import { ChatMessage, citationDistinctLabel, coverTone } from "@/components/book/bookHelpers";

function renderHighlightedExcerpt(excerpt: string, evidence?: string) {
  const cleanEvidence = (evidence || "").trim();
  if (!cleanEvidence || cleanEvidence === excerpt.trim()) {
    return cleanEvidence ? <mark className="chat-evidence-mark">{excerpt}</mark> : excerpt;
  }
  const idx = excerpt.indexOf(cleanEvidence);
  if (idx < 0) return excerpt;
  return (
    <>
      {excerpt.slice(0, idx)}
      <mark className="chat-evidence-mark">{cleanEvidence}</mark>
      {excerpt.slice(idx + cleanEvidence.length)}
    </>
  );
}

const STARTER_PROMPTS = [
  "Tóm tắt phần mở đầu",
  "Nhân vật chính là ai?",
  "Chủ đề chính của tác phẩm là gì?",
];

type ChatWorkspaceProps = {
  book: Book | null;
  bookTitle: string;
  bookLangLabel: string;
  chapterCount: number;
  messages: ChatMessage[];
  question: string;
  busy: boolean;
  error: string;
  onChangeQuestion: (value: string) => void;
  onSendQuestion: (promptText: string) => Promise<void>;
  onStopAsking: () => void;
  onNewConversation: () => void;
  onOpenSource: (event: React.MouseEvent<HTMLAnchorElement>, hit: SearchHit) => Promise<void>;
};

export default function ChatWorkspace({
  book,
  bookTitle,
  bookLangLabel,
  chapterCount,
  messages,
  question,
  busy,
  error,
  onChangeQuestion,
  onSendQuestion,
  onStopAsking,
  onNewConversation,
  onOpenSource,
}: ChatWorkspaceProps) {
  const [showSources, setShowSources] = useState(true);
  const [selectedCitations, setSelectedCitations] = useState<SearchHit[] | null>(null);
  const [copiedIndex, setCopiedIndex] = useState<number | null>(null);
  const chatScrollRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (chatScrollRef.current) {
      chatScrollRef.current.scrollTop = chatScrollRef.current.scrollHeight;
    }
  }, [messages]);

  const latestCitations =
    selectedCitations ??
    ([...messages].reverse().find(m => m.role === "assistant" && m.citations && m.citations.length > 0)?.citations || []);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setSelectedCitations(null);
    await onSendQuestion(question);
  }

  function handleComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      setSelectedCitations(null);
      void onSendQuestion(question);
    }
  }

  async function copyAnswer(text: string, index: number) {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedIndex(index);
      setTimeout(() => setCopiedIndex(current => (current === index ? null : current)), 1600);
    } catch { /* clipboard unavailable */ }
  }

  async function regenerateFrom(assistantIndex: number) {
    for (let i = assistantIndex - 1; i >= 0; i -= 1) {
      if (messages[i]?.role === "user") {
        setSelectedCitations(null);
        await onSendQuestion(messages[i].content);
        return;
      }
    }
  }

  return (
    <div className="chat-shell">
      <header className="chat-context-head">
        <div className="chat-context-book">
          <div className={`lib-cover-xs lib-cover-${coverTone(book?.source_language)}`} aria-hidden="true">
            <span>{(book?.source_language || "TXT").toUpperCase()}</span>
          </div>
          <div className="chat-context-meta">
            <div className="chat-context-title-row">
              <h1>{bookTitle}</h1>
              <span className="lib-lang-pill">{bookLangLabel} → Tiếng Việt</span>
            </div>
            <p className="small muted">
              {book?.author || book?.filename || "Folioryn"} · {chapterCount > 0 ? `${chapterCount} chương` : "Đang chuẩn bị"}
            </p>
          </div>
        </div>
        <div className="chat-context-actions">
          <button
            type="button"
            onClick={() => { setSelectedCitations(null); onNewConversation(); }}
            className="button secondary compact"
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <line x1="12" y1="5" x2="12" y2="19" />
              <line x1="5" y1="12" x2="19" y2="12" />
            </svg>
            <span>New conversation</span>
          </button>
          <button
            type="button"
            onClick={() => setShowSources(v => !v)}
            className={`button compact ${showSources ? "secondary" : "quiet"}`}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z" />
              <path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z" />
            </svg>
            <span>Sources ({latestCitations.length})</span>
          </button>
        </div>
      </header>

      <div className="chat-workspace-body">
        <main className="chat-column">
          <div ref={chatScrollRef} className="chat-scroll">
            <div className="chat-scroll-inner">
              {error && <p className="status error" role="alert">{error}</p>}

              <div className="chat-suggestions">
                <span className="small muted">Suggested:</span>
                {STARTER_PROMPTS.map(prompt => (
                  <button
                    key={prompt}
                    type="button"
                    onClick={() => { setSelectedCitations(null); void onSendQuestion(prompt); }}
                    disabled={busy || book?.status !== "ready"}
                    className="chat-chip"
                  >
                    {prompt}
                  </button>
                ))}
              </div>

              {messages.length === 0 && (
                <div className="chat-empty-note">
                  <p className="muted">
                    Đặt câu hỏi về nội dung cuốn sách. Mọi câu trả lời đều bám sát văn bản gốc và kèm trích dẫn kiểm chứng được.
                  </p>
                </div>
              )}

              <div className="chat-messages" aria-live="polite">
                {messages.map((message, index) =>
                  message.role === "user" ? (
                    <div className="chat-msg-user-wrap" key={message.id || index}>
                      <div className="chat-msg-user">
                        <p>{message.content}</p>
                      </div>
                    </div>
                  ) : (() => {
                    const isIncomplete = message.status === "incomplete_generation";
                    const isInsufficient = message.status === "insufficient_evidence";
                    const hasCitations = Boolean(message.citations && message.citations.length > 0);
                    const hasSpanEvidence = Boolean(
                      message.citations?.every(c => c.precision === "span" || c.precision === "sentence" || !c.precision),
                    );
                    const isPartial =
                      !isIncomplete &&
                      !isInsufficient &&
                      hasCitations &&
                      (message.grounding_level === "partial" || !hasSpanEvidence);
                    const isVerified = !isIncomplete && !isInsufficient && hasCitations && !isPartial;
                    const badgeLabel = isIncomplete
                      ? "Chưa hoàn chỉnh"
                      : isVerified
                        ? "Grounded"
                        : isPartial
                          ? "Grounded · Theo trang"
                          : "Chưa đủ căn cứ";
                    return (
                    <article className="chat-msg-assistant" key={message.id || index}>
                      <div className="chat-assistant-head">
                        <span className="preview-mark" aria-hidden="true">F</span>
                        <strong>Folioryn</strong>
                        <span className={`lib-status-pill ${isVerified ? "is-success" : "is-warning"}`}>
                          {badgeLabel}
                        </span>
                      </div>

                      <div className="chat-assistant-body">
                        <p>{message.content}</p>
                      </div>

                      {message.citations && message.citations.length > 0 && (
                        <div className="chat-citation-row">
                          {message.citations.map((hit, i, arr) => (
                            <button
                              key={i}
                              type="button"
                              onClick={() => { setSelectedCitations(message.citations || []); setShowSources(true); }}
                              className="chat-citation-pill"
                            >
                              {citationDistinctLabel(hit, i, arr)}
                            </button>
                          ))}
                        </div>
                      )}

                      <div className="chat-assistant-actions">
                        <button type="button" onClick={() => void copyAnswer(message.content, index)} className="chat-action-btn">
                          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                            <rect x="9" y="9" width="13" height="13" rx="2" ry="2" />
                            <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                          </svg>
                          <span>{copiedIndex === index ? "Copied" : "Copy"}</span>
                        </button>
                        <button type="button" disabled={busy} onClick={() => void regenerateFrom(index)} className="chat-action-btn">
                          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                            <polyline points="23 4 23 10 17 10" />
                            <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10" />
                          </svg>
                          <span>Regenerate</span>
                        </button>
                      </div>
                    </article>
                    );
                  })(),
                )}

                {busy && (
                  <article className="chat-msg-assistant" aria-label="Đang trả lời">
                    <div className="chat-assistant-head">
                      <span className="preview-mark" aria-hidden="true">F</span>
                      <strong>Folioryn</strong>
                      <span className="lib-status-pill is-processing">Đang tìm dẫn chứng…</span>
                    </div>
                    <div className="chat-assistant-body">
                      <p className="muted">Đang đối chiếu văn bản gốc và tổng hợp câu trả lời có trích dẫn…</p>
                    </div>
                  </article>
                )}
              </div>
            </div>
          </div>

          <div className="chat-composer-wrap">
            <form onSubmit={handleSubmit} className="chat-composer">
              <label className="sr-only" htmlFor="chat-question">Câu hỏi của bạn</label>
              <textarea
                id="chat-question"
                rows={2}
                minLength={3}
                maxLength={1000}
                required
                disabled={book?.status !== "ready"}
                placeholder={`Hỏi bất kỳ điều gì về ${bookTitle} (trả lời bằng Tiếng Việt có trích dẫn)...`}
                value={question}
                onChange={event => onChangeQuestion(event.target.value)}
                onKeyDown={handleComposerKeyDown}
              />
              <div className="chat-composer-foot">
                <span className="small muted">Answers grounded in book text · Tiếng Việt</span>
                <div className="chat-composer-btns">
                  {busy && (
                    <button type="button" onClick={onStopAsking} className="button quiet compact">
                      Stop
                    </button>
                  )}
                  <button type="submit" disabled={busy || book?.status !== "ready" || question.trim().length < 3} className="button compact">
                    <span>{busy ? "Đang trả lời…" : "Send"}</span>
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                      <line x1="12" y1="19" x2="12" y2="5" />
                      <polyline points="5 12 12 5 19 12" />
                    </svg>
                  </button>
                </div>
              </div>
            </form>
          </div>
        </main>

        {showSources && (
          <aside id="source-panel" aria-label="Cited source passages" className="chat-sources-panel">
            <div className="chat-sources-head">
              <h2>Cited Passages ({latestCitations.length})</h2>
              <button type="button" onClick={() => setShowSources(false)} aria-label="Close source panel" className="lib-icon-btn">
                ✕
              </button>
            </div>
            <div className="chat-sources-list">
              {latestCitations.length === 0 ? (
                <p className="small muted">Các đoạn trích dẫn sẽ hiển thị tại đây khi có câu trả lời.</p>
              ) : (
                latestCitations.map((hit, idx) => {
                  const displayExcerpt = hit.excerpt || hit.text;
                  const precisionText =
                    hit.precision === "span" || hit.precision === "sentence"
                      ? "Đoạn chứng cứ"
                      : "Theo trang";
                  return (
                    <div className="chat-source-card" key={`${hit.book_id}-${idx}`}>
                      <div className="chat-source-card-head">
                        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                          <span className="lib-lang-pill">{citationDistinctLabel(hit, idx, latestCitations)}</span>
                          <span className="small muted">{precisionText}</span>
                        </div>
                        <a href="#reader" onClick={event => void onOpenSource(event, hit)} className="chat-open-reader-link">
                          Open in Reader
                        </a>
                      </div>
                      {hit.translated_excerpt ? (
                        <>
                          <p className="chat-source-text">
                            {renderHighlightedExcerpt(hit.translated_excerpt, hit.translated_evidence_text || undefined)}
                          </p>
                          <p className="small muted" style={{ marginTop: 6, marginBottom: 0 }}>
                            Nguyên tác: {displayExcerpt}
                          </p>
                        </>
                      ) : (
                        <p className="chat-source-text">{renderHighlightedExcerpt(displayExcerpt, hit.evidence_text)}</p>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}
