"use client";

import { FormEvent, useState } from "react";
import { api, json } from "@/lib/api";
import type { Book, Chapter, Character, Glossary, TranslationJob } from "@/lib/types";
import { TARGET_LANGUAGE, statusName, translationErrorLabel, translationFallbackNotice } from "@/components/book/bookHelpers";

function TranslationJobCard({
  job,
  busy,
  act,
}: {
  job: TranslationJob;
  busy: boolean;
  act: (action: () => Promise<unknown>) => Promise<void>;
}) {
  const proposal = job.provider === "gemini" && job.status === "awaiting_fallback_approval" ? job.fallback_proposal : null;
  const providerName = job.provider === "gemini" ? "Gemini" : job.provider === "ollama" ? "Ollama" : "Dịch vụ dịch";
  return (
    <article className="record">
      <div className="actions">
        <strong>Tiếng Việt</strong>
        <span className="badge">{job.status === "awaiting_fallback_approval" ? "Đang chờ bạn chọn" : statusName(job.status)}</span>
      </div>
      <progress className="progress" max={Math.max(1, job.total_units)} value={job.completed_units} aria-label={`Đã dịch ${job.completed_units} trong ${job.total_units} đoạn`} />
      <p className="small muted">Đã dịch {job.completed_units}/{job.total_units} đoạn · {providerName}{job.provider === "ollama" ? ` (${job.model})` : ""}</p>
      {job.provider_history?.some(segment => segment.provider === "gemini") && job.provider_history?.some(segment => segment.provider === "ollama") && (
        <p className="small muted">Các đoạn trước được dịch bằng Gemini; các đoạn tiếp theo dùng Ollama.</p>
      )}
      <p className="small muted">
        Còn {job.remaining_requests ?? Math.max(0, job.max_requests - job.requests_used)} lượt yêu cầu · {job.remaining_tokens ?? Math.max(0, job.max_tokens - job.tokens_used)} token trong hạn mức
      </p>
      <p className="small muted">
        Đã đặt trước {job.tokens_used} token · Nhà cung cấp xác nhận {job.reported_tokens ?? 0} token{job.unknown_reserved_tokens ? ` · ${job.unknown_reserved_tokens} token chưa đối soát` : ""}
      </p>
      {(job.max_cost_microusd ?? 0) > 0 && (
        <p className="small muted">
          Chi phí Gemini dự tính đã dành ${((job.cost_used_microusd ?? 0) / 1_000_000).toFixed(2)} / ${((job.max_cost_microusd ?? 0) / 1_000_000).toFixed(2)} giới hạn.
        </p>
      )}
      {(() => {
        const fallbackNotice = translationFallbackNotice(job);
        if (fallbackNotice && job.status !== "failed") {
          return <p role="status" className="status">{fallbackNotice}</p>;
        }
        if (job.error_code) {
          return <p role="status" className="status error">{translationErrorLabel(job)}</p>;
        }
        return null;
      })()}
      {job.status === "waiting_retry" && job.next_attempt_at && (
        <p className="small muted">Dự kiến thử lại sau {new Date(job.next_attempt_at).toLocaleString("vi-VN")}.</p>
      )}
      {proposal && (
        <div className="status">
          <p>Gemini chưa thể tiếp tục. Bạn có thể chờ Gemini hoặc tiếp tục các đoạn còn lại bằng Ollama. Các đoạn đã dịch vẫn được giữ nguyên.</p>
          <div className="actions">
            <button className="button" disabled={busy} onClick={() => void act(() => api(`/translation/jobs/${job.id}/fallback/${proposal.id}`, json({ decision: "approve" })))}>
              Chuyển sang Ollama
            </button>
            <button className="button quiet" disabled={busy} onClick={() => void act(() => api(`/translation/jobs/${job.id}/fallback/${proposal.id}`, json({ decision: "decline" })))}>
              Chờ Gemini
            </button>
          </div>
        </div>
      )}
      <div className="actions">
        {["queued", "running", "waiting_retry"].includes(job.status) && (
          <button className="button quiet" disabled={busy} onClick={() => void act(() => api(`/translation/jobs/${job.id}/pause`, { method: "POST" }))}>Tạm dừng</button>
        )}
        {job.status === "paused" && (
          <button className="button quiet" disabled={busy} onClick={() => void act(() => api(`/translation/jobs/${job.id}/resume`, { method: "POST" }))}>Tiếp tục</button>
        )}
        {job.status === "failed" && job.retry_eligible && (
          <button className="button quiet" disabled={busy} onClick={() => void act(() => api(`/translation/jobs/${job.id}/retry`, { method: "POST" }))}>Thử lại</button>
        )}
        {!(["completed", "canceled"].includes(job.status)) && (
          <button className="button quiet" disabled={busy} onClick={() => void act(() => api(`/translation/jobs/${job.id}/cancel`, { method: "POST" }))}>Hủy</button>
        )}
      </div>
    </article>
  );
}

type TranslationWorkspaceProps = {
  book: Book | null;
  bookTitle: string;
  bookLangLabel: string;
  chapters: Chapter[];
  jobs: TranslationJob[];
  glossary: Glossary[];
  characters: Character[];
  busy: boolean;
  error: string;
  act: (action: () => Promise<unknown>) => Promise<void>;
  onCreateJob: (event: FormEvent) => Promise<void>;
  onOpenChapterInReader: (chapterId: string) => void;
  onOpenReader: () => void;
};

export default function TranslationWorkspace({
  book,
  bookTitle,
  bookLangLabel,
  chapters,
  jobs,
  glossary,
  characters,
  busy,
  error,
  act,
  onCreateJob,
  onOpenChapterInReader,
  onOpenReader,
}: TranslationWorkspaceProps) {
  const [chapterFilter, setChapterFilter] = useState<"all" | "completed" | "paused" | "failed" | "pending">("all");
  const [editingLang, setEditingLang] = useState(false);

  async function updateSourceLanguage(nextCode: string) {
    if (!book || !nextCode || nextCode === book.source_language) {
      setEditingLang(false);
      return;
    }
    await act(() => api(`/storage/books/${book.id}`, { ...json({ source_language: nextCode }), method: "PATCH" }));
    setEditingLang(false);
  }

  const activeJob = jobs[0] || null;
  const activeJobRunning = Boolean(activeJob && ["queued", "running", "waiting_retry"].includes(activeJob.status));
  const activeJobPaused = activeJob?.status === "paused";
  const activeJobFailed = Boolean(activeJob && activeJob.status === "failed" && activeJob.retry_eligible);

  let firstPendingMarked = false;
  const chapterRows = chapters.map(ch => {
    const runStatus = ch.translations?.find(t => t.target_language === TARGET_LANGUAGE)?.status;
    let state: "completed" | "translating" | "paused" | "failed" | "pending" = "pending";
    if (runStatus === "complete") {
      state = "completed";
    } else if (runStatus === "failed") {
      state = "failed";
    } else if (runStatus === "paused") {
      state = "paused";
    } else if (runStatus === "running") {
      state = "translating";
    } else if (!firstPendingMarked && activeJob) {
      firstPendingMarked = true;
      if (activeJob.status === "running" || activeJob.status === "queued" || activeJob.status === "waiting_retry") {
        state = "translating";
      } else if (activeJob.status === "paused") {
        state = "paused";
      } else if (activeJob.status === "failed") {
        state = "failed";
      }
    }
    return { chapter: ch, state };
  });

  const completedCount = chapterRows.filter(r => r.state === "completed").length;
  const pausedOrActiveCount = chapterRows.filter(r => r.state === "paused" || r.state === "translating").length;
  const failedCount = chapterRows.filter(r => r.state === "failed").length;
  const pendingCount = chapterRows.filter(r => r.state === "pending").length;
  const filteredChapterRows = chapterRows.filter(r => {
    if (chapterFilter === "all") return true;
    if (chapterFilter === "paused") return r.state === "paused" || r.state === "translating";
    return r.state === chapterFilter;
  });

  const overallPct = activeJob && activeJob.total_units > 0
    ? Math.round((activeJob.completed_units / activeJob.total_units) * 100)
    : chapters.length > 0
    ? Math.round((completedCount / chapters.length) * 100)
    : 0;

  return (
    <div className="tr-shell">
      <header className="tr-topbar">
        <div className="tr-topbar-meta">
          <div className="tr-topbar-title-row">
            <h1>Translation Workspace</h1>
            <span className="lib-lang-pill">{bookLangLabel} → Tiếng Việt</span>
            {book && (editingLang || ["und", "mul", "vi"].includes(book.source_language || "")) ? (
              <label className="small muted" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                <span>Sửa nguồn:</span>
                <select
                  aria-label="Chọn ngôn ngữ nguồn"
                  disabled={busy}
                  value={book.source_language || "und"}
                  onChange={e => void updateSourceLanguage(e.target.value)}
                  style={{ fontSize: 12, padding: "2px 6px", borderRadius: 6 }}
                >
                  <option value="zh-cn">简体中文 (Trung Giản thể)</option>
                  <option value="zh-tw">繁體中文 (Trung Phồn thể)</option>
                  <option value="zh">中文 (Tiếng Trung)</option>
                  <option value="ja">日本語 (Tiếng Nhật)</option>
                  <option value="ko">한국어 (Tiếng Hàn)</option>
                  <option value="en">English</option>
                  <option value="fr">Français</option>
                  <option value="vi">Tiếng Việt</option>
                </select>
              </label>
            ) : book ? (
              <button
                type="button"
                className="chat-action-btn"
                onClick={() => setEditingLang(true)}
                title="Sửa ngôn ngữ nguồn nếu nhận diện chưa đúng"
              >
                Đổi ngôn ngữ
              </button>
            ) : null}
          </div>
          <p className="small muted">{bookTitle} · Tự động nhận diện ngôn ngữ nguồn</p>
        </div>

        {book?.source_language === "vi" ? (
          <span className="lib-status-pill is-success">Sách đã bằng Tiếng Việt</span>
        ) : activeJobRunning && activeJob ? (
          <button
            type="button"
            disabled={busy}
            onClick={() => void act(() => api(`/translation/jobs/${activeJob.id}/pause`, { method: "POST" }))}
            className="button secondary"
          >
            Tạm dừng dịch
          </button>
        ) : activeJobPaused && activeJob ? (
          <button
            type="button"
            disabled={busy}
            onClick={() => void act(() => api(`/translation/jobs/${activeJob.id}/resume`, { method: "POST" }))}
            className="button"
          >
            Tiếp tục dịch
          </button>
        ) : activeJobFailed && activeJob ? (
          <button
            type="button"
            disabled={busy}
            onClick={() => void act(() => api(`/translation/jobs/${activeJob.id}/retry`, { method: "POST" }))}
            className="button"
          >
            Thử lại dịch sách
          </button>
        ) : activeJob?.status === "completed" ? (
          <button type="button" onClick={onOpenReader} className="button">
            Mở trong Reader
          </button>
        ) : (
          <form onSubmit={onCreateJob}>
            <button type="submit" disabled={busy || !chapters.length} className="button">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                <polygon points="5 3 19 12 5 21 5 3" />
              </svg>
              <span>Dịch sách</span>
            </button>
          </form>
        )}
      </header>

      <div className="tr-content">
        {error && <p className="status error" role="alert">{error}</p>}

        <section className="tr-summary-card">
          <div className="tr-summary-top">
            <div>
              <h2>{completedCount} trong {chapters.length} chương đã dịch</h2>
              <p className="muted">
                {completedCount > 0
                  ? `Các chương đã xong sẵn sàng trong Reader & Ask AI, đồng bộ với Book Memory (${characters.length} dữ kiện nhân vật, ${glossary.length} thuật ngữ).`
                  : "Bấm “Dịch sách” để hệ thống tự động dịch lần lượt từ chương đầu đến chương cuối."}
              </p>
            </div>
            <span className="tr-summary-pct">{overallPct}%</span>
          </div>
          <div className="lib-progress-track" style={{ height: 8 }}>
            <div className="lib-progress-fill is-success" style={{ width: `${overallPct}%` }} />
          </div>
        </section>

        {activeJob?.provider === "gemini" && activeJob.status === "awaiting_fallback_approval" && activeJob.fallback_proposal && (
          <div className="status">
            <p style={{ marginBottom: 10 }}>
              Gemini chưa thể tiếp tục. Bạn có thể chờ Gemini hoặc chuyển các phần còn lại sang Ollama (bản đã dịch được giữ nguyên).
            </p>
            <div className="actions">
              <button
                type="button"
                className="button compact"
                disabled={busy}
                onClick={() => void act(() => api(`/translation/jobs/${activeJob.id}/fallback/${activeJob.fallback_proposal!.id}`, json({ decision: "approve" })))}
              >
                Chuyển sang Ollama
              </button>
              <button
                type="button"
                className="button quiet compact"
                disabled={busy}
                onClick={() => void act(() => api(`/translation/jobs/${activeJob.id}/fallback/${activeJob.fallback_proposal!.id}`, json({ decision: "decline" })))}
              >
                Chờ Gemini
              </button>
            </div>
          </div>
        )}

        {(() => {
          if (!activeJob) return null;
          const fallbackNotice = translationFallbackNotice(activeJob);
          if (fallbackNotice && activeJob.status !== "failed") {
            return <p role="status" className="status">{fallbackNotice}</p>;
          }
          if (activeJob.error_code) {
            return <p role="status" className="status error">{translationErrorLabel(activeJob)}</p>;
          }
          return null;
        })()}

        <div className="tr-filters">
          <div className="lib-filter-group" role="group" aria-label="Lọc trạng thái chương">
            <button type="button" onClick={() => setChapterFilter("all")} className={`lib-filter-btn${chapterFilter === "all" ? " is-active" : ""}`}>
              Tất cả ({chapters.length})
            </button>
            <button type="button" onClick={() => setChapterFilter("completed")} className={`lib-filter-btn${chapterFilter === "completed" ? " is-active" : ""}`}>
              Completed ({completedCount})
            </button>
            <button type="button" onClick={() => setChapterFilter("paused")} className={`lib-filter-btn${chapterFilter === "paused" ? " is-active" : ""}`}>
              Translating / Paused ({pausedOrActiveCount})
            </button>
            <button type="button" onClick={() => setChapterFilter("failed")} className={`lib-filter-btn${chapterFilter === "failed" ? " is-active" : ""}`}>
              Failed ({failedCount})
            </button>
            <button type="button" onClick={() => setChapterFilter("pending")} className={`lib-filter-btn${chapterFilter === "pending" ? " is-active" : ""}`}>
              Queued ({pendingCount})
            </button>
          </div>
          <span className="small muted">Ngôn ngữ đích: Tiếng Việt (mặc định)</span>
        </div>

        <section aria-label="Tiến trình dịch theo chương" className="tr-chapter-list">
          {filteredChapterRows.length === 0 ? (
            <div className="tr-chapter-row">
              <span className="muted">Không có chương nào ở trạng thái này.</span>
            </div>
          ) : (
            filteredChapterRows.map(({ chapter, state }) => {
              const chTitle = chapter.title.startsWith("Section ") ? `Phần ${chapter.ordinal}` : chapter.title;
              return (
                <div key={chapter.id} className={`tr-chapter-row${state === "translating" ? " is-translating" : ""}`}>
                  <div className="tr-chapter-info">
                    <div className="tr-chapter-head">
                      <span className="tr-chapter-num">Ch. {chapter.ordinal}</span>
                      <h3>{chTitle}</h3>
                    </div>
                    {state === "completed" && <p className="small muted">Sẵn sàng trong Bilingual Reader &amp; Ask AI</p>}
                    {state === "translating" && (
                      <div className="tr-chapter-progress">
                        <div className="lib-progress-track">
                          <div className="lib-progress-fill is-success" style={{ width: `${overallPct}%` }} />
                        </div>
                      </div>
                    )}
                    {state === "paused" && <p className="small muted">Đã tạm dừng — bấm “Tiếp tục dịch” để chạy tiếp không mất tiến độ</p>}
                    {state === "failed" && <p className="small" style={{ color: "var(--error)" }}>Bị gián đoạn trong quá trình xử lý</p>}
                    {state === "pending" && <p className="small muted">Đang chờ trong hàng đợi dịch tự động</p>}
                  </div>

                  <div className="tr-chapter-right">
                    {state === "completed" && (
                      <>
                        <span className="lib-status-pill is-success">Completed</span>
                        <button type="button" onClick={() => onOpenChapterInReader(chapter.id)} className="button secondary compact">
                          Open in Reader
                        </button>
                      </>
                    )}
                    {state === "translating" && <span className="lib-status-pill is-success">Translating · {overallPct}%</span>}
                    {state === "paused" && <span className="lib-status-pill is-warning">Paused</span>}
                    {state === "failed" && <span className="lib-status-pill is-error">Failed</span>}
                    {state === "pending" && <span className="lib-status-pill is-subtle">Queued</span>}
                  </div>
                </div>
              );
            })
          )}
        </section>

        <details className="tr-details">
          <summary>Translation consistency &amp; technical details</summary>
          <p className="small muted" style={{ marginTop: 10 }}>
            Hệ thống tự động áp dụng Book Memory đã duyệt (tên nhân vật, đại từ xưng hô và thuật ngữ) xuyên suốt các chương để giữ văn phong nhất quán.
          </p>
          {jobs.map(job => (
            <TranslationJobCard key={job.id} job={job} busy={busy} act={act} />
          ))}
        </details>
      </div>
    </div>
  );
}
