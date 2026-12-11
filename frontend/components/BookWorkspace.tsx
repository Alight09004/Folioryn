"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import WorkspaceSidebar, { type BookTab } from "@/components/WorkspaceSidebar";
import ReaderWorkspace, { type CitationBanner } from "@/components/book/ReaderWorkspace";
import TranslationWorkspace from "@/components/book/TranslationWorkspace";
import ChatWorkspace from "@/components/book/ChatWorkspace";
import MemoryWorkspace from "@/components/book/MemoryWorkspace";
import SearchWorkspace from "@/components/book/SearchWorkspace";
import {
  ChatMessage,
  TARGET_LANGUAGE,
  ingestionStageName,
  languageName,
  statusName,
} from "@/components/book/bookHelpers";
import { ingestionWarningLabel } from "@/lib/ingestionWarnings";
import { api, json, ApiError } from "@/lib/api";
import type {
  Book,
  Chapter,
  Character,
  ChatAnswer,
  Glossary,
  IngestionJob,
  Profile,
  Proposal,
  ReaderHighlight,
  ReaderPage,
  SearchHit,
  TranslationJob,
} from "@/lib/types";

type Conversation = { id: string; book_id: string; title: string };
type ReviewSummary = {
  review_eligible: boolean; coverage_verified: boolean; quality_state: string;
  warning_groups: { code: string; severity: string; count: number; pages: number[] }[];
  pages: { page: number; method: string; confidence: number | null; needs_review: boolean; correction_recorded: boolean }[];
};
type ReviewPage = { page: number; warnings: string[]; blocks: { text: string }[]; nontext_eligible: boolean };

export default function BookWorkspace({ bookId }: { bookId: string }) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const initialTab = searchParams.get("tab");
  const validTab: BookTab =
    initialTab === "translation" || initialTab === "memory" || initialTab === "search" || initialTab === "chat"
      ? initialTab
      : "read";

  const [tab, setTab] = useState<BookTab>(validTab);
  const [book, setBook] = useState<Book | null>(null);
  const [ingestion, setIngestion] = useState<IngestionJob | null>(null);
  const [review, setReview] = useState<ReviewSummary | null>(null);
  const [reviewPage, setReviewPage] = useState<ReviewPage | null>(null);
  const [selectedReviewPage, setSelectedReviewPage] = useState<number | null>(null);
  const [correctionText, setCorrectionText] = useState("");
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [chapterId, setChapterId] = useState("");
  const [reader, setReader] = useState<ReaderPage | null>(null);
  const [readerNeedsPreparation, setReaderNeedsPreparation] = useState(false);
  const [offset, setOffset] = useState(0);
  const [jobs, setJobs] = useState<TranslationJob[]>([]);
  const [glossary, setGlossary] = useState<Glossary[]>([]);
  const [characters, setCharacters] = useState<Character[]>([]);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const [citation, setCitation] = useState<CitationBanner | null>(null);
  const [highlights, setHighlights] = useState<Record<string, ReaderHighlight>>({});
  const [focusMode, setFocusMode] = useState(false);

  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [conversationId, setConversationId] = useState("");
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [recentBooks, setRecentBooks] = useState<Book[]>([]);
  const askAbortRef = useRef<AbortController | null>(null);
  const skipFetchConvIdRef = useRef<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [me, libraryRows, item] = await Promise.all([
        api<Profile>("/auth/me").catch(() => null),
        api<Book[]>("/storage/books?offset=0&limit=5").catch(() => [] as Book[]),
        api<Book>(`/storage/books/${bookId}`),
      ]);
      if (me) setProfile(me);
      setRecentBooks(libraryRows);
      setBook(item);
      const ingestions = await api<IngestionJob[]>(`/ingestion/jobs?book_id=${bookId}`).catch(() => [] as IngestionJob[]);
      setIngestion(ingestions[0] || null);
      if (item.status !== "ready") {
        setChapters([]);
        setJobs([]);
        setError("");
        return;
      }
      const [rows, runs, convRows] = await Promise.all([
        api<Chapter[]>(`/translation/books/${bookId}/chapters`),
        api<TranslationJob[]>(`/translation/books/${bookId}/jobs`),
        api<Conversation[]>(`/chat/conversations?book_id=${bookId}`),
      ]);
      setChapters(rows);
      setJobs(runs);
      setChapterId(current => current || rows[0]?.id || "");
      setConversations(convRows);
      if (convRows[0]) setConversationId(current => current || convRows[0].id);
      setError("");
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 401) {
        router.replace("/login");
        return;
      }
      setError(reason instanceof Error ? reason.message : "Could not open this book.");
    }
  }, [bookId, router]);

  const loadMemory = useCallback(() => {
    Promise.all([
      api<Glossary[]>(`/translation/books/${bookId}/glossary`),
      api<Character[]>(`/translation/books/${bookId}/characters`),
      ...(tab === "memory" ? jobs.slice(0, 1).map(job => api<Proposal[]>(`/translation/jobs/${job.id}/proposals`)) : []),
    ])
      .then(([g, c, p]) => {
        setGlossary(g);
        setCharacters(c);
        if (tab === "memory") setProposals((p as Proposal[]) || []);
      })
      .catch(reason => {
        if (tab === "memory") setError(reason instanceof Error ? reason.message : "Memory unavailable.");
      });
  }, [bookId, jobs, tab]);

  useEffect(() => { void refresh(); }, [refresh]);

  useEffect(() => {
    if (!ingestion || ingestion.status !== "needs_review") { setReview(null); return; }
    api<ReviewSummary>(`/ingestion/jobs/${ingestion.id}/review`)
      .then(value => { setReview(value); setSelectedReviewPage(current => current ?? value.pages[0]?.page ?? null); })
      .catch(() => setReview(null));
  }, [ingestion]);

  useEffect(() => {
    if (!ingestion || selectedReviewPage === null) { setReviewPage(null); return; }
    api<ReviewPage>(`/ingestion/jobs/${ingestion.id}/pages/${selectedReviewPage}`)
      .then(value => { setReviewPage(value); setCorrectionText(value.blocks.map(block => block.text).join("\n\n")); })
      .catch(() => setReviewPage(null));
  }, [ingestion, selectedReviewPage]);

  useEffect(() => {
    if (!chapterId) return;
    api<ReaderPage>(
      `/translation/books/${bookId}/chapters/${chapterId}/reader?target_language=${encodeURIComponent(TARGET_LANGUAGE)}&offset=${offset}&limit=50`,
    )
      .then(value => { setReader(value); setReaderNeedsPreparation(false); })
      .catch(reason => {
        setReader(null);
        if (reason instanceof ApiError && reason.status === 404) setReaderNeedsPreparation(true);
        else setError(reason instanceof Error ? reason.message : "Reader unavailable.");
      });
    api<ReaderHighlight[]>(`/translation/books/${bookId}/highlights?chapter_id=${encodeURIComponent(chapterId)}`)
      .then(rows => {
        const mapped: Record<string, ReaderHighlight> = {};
        for (const row of rows) mapped[row.unit_id] = row;
        setHighlights(mapped);
      })
      .catch(() => setHighlights({}));
  }, [bookId, chapterId, offset, jobs]);

  useEffect(() => {
    if (tab === "memory" || tab === "translation" || book?.status === "ready") loadMemory();
  }, [tab, book?.status, loadMemory]);

  useEffect(() => {
    if (!conversationId || tab !== "chat") return;
    if (skipFetchConvIdRef.current === conversationId) {
      skipFetchConvIdRef.current = null;
      return;
    }
    api<ChatMessage[]>(`/chat/conversations/${conversationId}/messages`).then(setMessages).catch(() => setMessages([]));
  }, [conversationId, tab]);

  useEffect(() => {
    if (!book || book.status === "ready" || ["failed", "ocr_required", "needs_review", "incomplete", "canceled"].includes(book.extraction_status || book.status)) return;
    const timer = setInterval(() => void refresh(), 5000);
    return () => clearInterval(timer);
  }, [book, refresh]);

  useEffect(() => {
    if (!jobs.some(job => !["completed", "failed", "canceled", "paused", "budget_exhausted", "awaiting_fallback_approval"].includes(job.status))) return;
    const timer = setInterval(() => void refresh(), 5000);
    return () => clearInterval(timer);
  }, [jobs, refresh]);

  async function act(action: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await action();
      await refresh();
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : "Không thể hoàn tất thao tác.";
      setError(
        message.includes("Gemini translation is not configured") || message.includes("Gemini translation pricing is not configured")
          ? "Gemini chưa được cấu hình đủ để dịch. Vui lòng liên hệ người quản trị."
          : message.includes("Local Ollama model is unavailable")
          ? "Ollama chưa sẵn sàng hoặc không đáp ứng định dạng dịch. Hãy thử lại khi mô hình đã sẵn sàng."
          : message.includes("Fallback proposal is no longer valid")
          ? "Lựa chọn chuyển dịch đã hết hiệu lực. Trang sẽ cập nhật trạng thái mới."
          : message,
      );
    } finally {
      setBusy(false);
    }
  }

  async function createJob(event: FormEvent) {
    event.preventDefault();
    await act(() =>
      api(`/translation/books/${bookId}/jobs`, json({
        target_language: TARGET_LANGUAGE,
        max_requests: 100,
        max_tokens: 200000,
        max_cost_microusd: 500000,
        max_batch_units: 4,
        max_attempts: 3,
      })),
    );
  }

  async function sendQuestion(promptText: string) {
    const trimmed = promptText.trim();
    if (trimmed.length < 3 || busy) return;
    askAbortRef.current?.abort();
    const controller = new AbortController();
    askAbortRef.current = controller;
    setBusy(true);
    setError("");
    setQuestion("");
    setMessages(current => [...current, { role: "user", content: trimmed }]);
    try {
      let id = conversationId;
      if (!id) {
        const created = await api<Conversation>("/chat/conversations", {
          ...json({ book_id: bookId, title: trimmed.slice(0, 80) }),
          signal: controller.signal,
        });
        id = created.id;
        skipFetchConvIdRef.current = id;
        setConversationId(id);
        setConversations(current => [created, ...current]);
      }
      const answer = await api<ChatAnswer>("/chat/ask", {
        ...json({ book_id: bookId, question: trimmed, conversation_id: id }),
        signal: controller.signal,
      });
      setMessages(current => [
        ...current,
        {
          role: "assistant",
          content: answer.answer,
          citations: answer.citations,
          status: answer.status,
          grounding_level: answer.grounding_level,
          locator_verified: answer.locator_verified,
          claim_supported: answer.claim_supported,
        },
      ]);
    } catch (reason) {
      if (reason instanceof Error && reason.name === "AbortError") return;
      setError(reason instanceof Error ? reason.message : "Không thể gửi câu hỏi.");
    } finally {
      askAbortRef.current = null;
      setBusy(false);
    }
  }

  function stopAsking() {
    askAbortRef.current?.abort();
    askAbortRef.current = null;
    setBusy(false);
  }

  function startNewConversation() {
    stopAsking();
    setConversationId("");
    setMessages([]);
    setTab("chat");
  }

  async function openSource(event: React.MouseEvent<HTMLAnchorElement>, hit: SearchHit) {
    event.preventDefault();
    setError("");
    if (!hit.chapter_id) {
      setError("This legacy citation has no chapter anchor.");
      return;
    }
    if (!hit.canonical_version || hit.canonical_version === book?.canonical_version) {
      setChapterId(hit.chapter_id);
      setOffset(0);
    }
    const spanStart = typeof hit.evidence_start === "number" ? hit.evidence_start : hit.source_start;
    const spanEnd = typeof hit.evidence_end === "number" ? hit.evidence_end : hit.source_end;
    if (hit.canonical_version && typeof spanStart === "number" && typeof spanEnd === "number") {
      try {
        const passage = await api<{ text: string; locator: Record<string, unknown> | null; chapter_id: string }>(
          `/ingestion/books/${bookId}/source-span?canonical_version=${encodeURIComponent(hit.canonical_version)}&start=${spanStart}&end=${spanEnd}`,
        );
        setCitation({
          text: passage.text,
          locator: passage.locator,
          chapter_id: passage.chapter_id,
          unit_id: hit.source_unit_ids?.[0] || "",
          ordinal: 0,
          evidence_text: hit.evidence_text || passage.text,
          precision: hit.precision,
        });
        setTab("read");
        window.scrollTo({ top: 0, behavior: "smooth" });
        return;
      } catch (reason) {
        if (!hit.source_unit_ids?.[0]) {
          setError(reason instanceof Error ? reason.message : "Không mở được đoạn nguồn.");
          return;
        }
      }
    }
    const unitId = hit.source_unit_ids?.[0];
    if (unitId) {
      try {
        const passage = await api<{ text: string; locator: Record<string, unknown> | null; chapter_id: string; unit_id: string; ordinal: number }>(
          `/ingestion/books/${bookId}/units/${unitId}/source`,
        );
        setCitation(passage);
        setOffset(Math.floor(Math.max(0, passage.ordinal - 1) / 50) * 50);
      } catch (reason) {
        setCitation(null);
        setError(reason instanceof Error ? reason.message : "Source passage unavailable.");
      }
    } else {
      setCitation(null);
    }
    setTab("read");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  async function toggleHighlight(unitId: string) {
    if (!chapterId) return;
    const existing = highlights[unitId];
    try {
      if (existing) {
        await api<void>(`/translation/books/${bookId}/units/${unitId}/highlight`, { method: "DELETE" });
        setHighlights(current => {
          const next = { ...current };
          delete next[unitId];
          return next;
        });
      } else {
        const created = await api<ReaderHighlight>(
          `/translation/books/${bookId}/chapters/${chapterId}/units/${unitId}/highlight`,
          json({ color: "blue" }),
        );
        setHighlights(current => ({ ...current, [unitId]: created }));
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Không thể lưu đánh dấu.");
    }
  }

  async function logout() {
    try {
      await api<void>("/auth/logout", { method: "POST" });
      router.replace("/");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Đăng xuất thất bại.");
    }
  }

  const bookTitle = book?.title || book?.filename || "Đang mở sách…";
  const bookLangLabel = languageName(book?.source_language);
  const latestJob = jobs[0];
  const translationProgress = latestJob
    ? (latestJob.total_units > 0
        ? Math.min(100, Math.max(0, Math.round((latestJob.completed_units * 100) / latestJob.total_units)))
        : latestJob.status === "completed" ? 100 : 0)
    : (book?.translation_progress ?? null);
  const translationStatus = latestJob?.status ?? book?.translation_status ?? null;
  const showFullReader = tab === "read" && book?.status === "ready" && chapters.length > 0 && !readerNeedsPreparation;
  const showFullTranslation = tab === "translation" && book?.status === "ready";

  return (
    <div className="lib-layout">
      {!(focusMode && showFullReader) && (
        <WorkspaceSidebar
          activeSection={tab}
          profile={profile}
          books={recentBooks}
          activeBookId={bookId}
          conversations={conversations}
          activeConversationId={conversationId}
          onNewChat={startNewConversation}
          onUpload={() => router.push("/library#upload")}
          onSearchWorkspace={() => setTab("search")}
          onSelectTab={next => { setFocusMode(false); setTab(next); }}
          onSelectConversation={id => { setFocusMode(false); setConversationId(id); setTab("chat"); }}
          onRenameConversation={(id, title) => setConversations(cur => cur.map(c => (c.id === id ? { ...c, title } : c)))}
          onDeleteConversation={id => {
            setConversations(cur => cur.filter(c => c.id !== id));
            if (conversationId === id) {
              setConversationId("");
              setMessages([]);
            }
          }}
          onLogout={() => void logout()}
          translationProgress={translationProgress}
          translationStatus={translationStatus}
        />
      )}

      <div className="lib-main">
        {showFullReader ? (
          <ReaderWorkspace
            bookTitle={bookTitle}
            bookLangLabel={bookLangLabel}
            sourceLanguage={book?.source_language}
            chapters={chapters}
            chapterId={chapterId}
            reader={reader}
            offset={offset}
            error={error}
            citation={citation}
            highlights={highlights}
            preferences={profile?.preferences}
            focusMode={focusMode}
            onToggleFocus={() => setFocusMode(v => !v)}
            onSelectChapter={nextId => { setChapterId(nextId); setOffset(0); setCitation(null); }}
            onChangeOffset={setOffset}
            onToggleHighlight={toggleHighlight}
            onAskAboutPassage={text => {
              setFocusMode(false);
              setQuestion(`Giải thích ý nghĩa và ngữ cảnh của đoạn sau:\n\n"${text.trim().slice(0, 400)}"`);
              setTab("chat");
            }}
          />
        ) : showFullTranslation ? (
          <TranslationWorkspace
            book={book}
            bookTitle={bookTitle}
            bookLangLabel={bookLangLabel}
            chapters={chapters}
            jobs={jobs}
            glossary={glossary}
            characters={characters}
            busy={busy}
            error={error}
            act={act}
            onCreateJob={createJob}
            onOpenChapterInReader={nextId => { setChapterId(nextId); setOffset(0); setCitation(null); setTab("read"); }}
            onOpenReader={() => setTab("read")}
          />
        ) : tab === "chat" ? (
          <ChatWorkspace
            book={book}
            bookTitle={bookTitle}
            bookLangLabel={bookLangLabel}
            chapterCount={chapters.length}
            messages={messages}
            question={question}
            busy={busy}
            error={error}
            onChangeQuestion={setQuestion}
            onSendQuestion={sendQuestion}
            onStopAsking={stopAsking}
            onNewConversation={startNewConversation}
            onOpenSource={openSource}
          />
        ) : tab === "memory" ? (
          <MemoryWorkspace
            bookId={bookId}
            bookTitle={book?.title || book?.filename}
            bookAuthor={book?.author}
            chaptersCount={chapters.length}
            glossary={glossary}
            characters={characters}
            proposals={proposals}
            jobs={jobs}
            busy={busy}
            error={error}
            act={act}
            onReloadMemory={loadMemory}
          />
        ) : tab === "search" ? (
          <SearchWorkspace
            bookId={bookId}
            bookTitle={bookTitle}
            bookLangLabel={bookLangLabel}
            chaptersCount={chapters.length}
            chapters={chapters}
            error={error}
            onOpenSource={openSource}
            onError={setError}
            onAskAboutPassage={(prompt) => {
              setFocusMode(false);
              setQuestion(prompt);
              setTab("chat");
            }}
          />
        ) : (
          <main className="lib-content">
            <div className="workspace-head" style={{ paddingTop: 12 }}>
              <p className="eyebrow">Your private book</p>
              <h1>{bookTitle}</h1>
              <p className="muted">
                {bookLangLabel} - {book?.filename} {book?.source_format ? `· ${book.source_format.toUpperCase()}` : ""}
              </p>
              {book && <span className="badge">{statusName(book.status === "ready" ? "ready" : (book.extraction_status || book.status))}</span>}
            </div>
            {error && <p className="status error" role="alert">{error}</p>}
            {ingestion && ingestion.status === "needs_review" && review && (
              <div className="status" role="status">
                <strong>Cần đối chiếu bản gốc</strong>
                <p>{review.pages.length} trang cần xem · {ingestion.warnings.length} cảnh báo được nhóm theo nguyên nhân.</p>
                <ul>{review.warning_groups.map(group => <li key={group.code}>
                  {ingestionWarningLabel(group.pages.length === 1
                    ? `${group.code}_page:${group.pages[0]}` : group.code)} · {group.count} {group.pages.length ? "trang" : "cảnh báo"}
                </li>)}</ul>
                {review.pages.length > 0 && <div className="actions" aria-label="Trang cần kiểm tra">
                  {review.pages.map(page => <button key={page.page} type="button"
                    className="button quiet" aria-pressed={selectedReviewPage === page.page}
                    onClick={() => setSelectedReviewPage(page.page)}>Trang PDF {page.page}{page.correction_recorded ? " · đã sửa" : ""}</button>)}
                </div>}
                {selectedReviewPage !== null && reviewPage?.page === selectedReviewPage && <div
                  style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: 20 }}>
                  <div><strong>Bản scan · trang PDF {selectedReviewPage}</strong>
                    {/* The owner-checked endpoint serves a bounded page rendering. */}
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img style={{ width: "100%", height: "auto" }} alt={`Bản scan trang PDF ${selectedReviewPage}`}
                      src={`/backend/ingestion/jobs/${ingestion.id}/pages/${selectedReviewPage}/scan`} />
                  </div>
                  <div><strong>Văn bản đã trích xuất</strong>
                    <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: 560, overflow: "auto" }}>
                      {reviewPage.blocks.map(block => block.text).join("\n\n") || "Chưa nhận diện được chữ trên trang này."}
                    </pre>
                    <label htmlFor="page-correction">Sửa theo bản scan</label>
                    <textarea id="page-correction" value={correctionText} rows={8}
                      onChange={event => setCorrectionText(event.target.value)} />
                    <button type="button" className="button secondary" disabled={busy || !correctionText.trim()}
                      onClick={() => void act(() => api(
                        `/ingestion/jobs/${ingestion.id}/pages/${selectedReviewPage}/corrections`,
                        json({ text: correctionText, reason: "Đã đối chiếu với bản scan và sửa văn bản trang này." }),
                      ))}>Lưu bản sửa cho trang này</button>
                    {reviewPage.nontext_eligible && <button type="button" className="button quiet" disabled={busy}
                      onClick={() => void act(() => api(
                        `/ingestion/jobs/${ingestion.id}/pages/${selectedReviewPage}/corrections`,
                        json({ action: "confirm_nontext", text: "",
                          role: selectedReviewPage === ingestion.expected_sections ? "back_matter" : "illustration",
                          reason: "Đã xem bản scan và xác nhận trang không có văn bản truyện." }),
                      ))}>Xác nhận trang không có văn bản truyện</button>}
                  </div>
                </div>}
              </div>
            )}
            {book && !["ready"].includes(book.status) && (
              <div className="status">
                <strong>{statusName(book.extraction_status || book.status)}</strong>
                <p className="small">
                  {book.extraction_status === "ocr_required"
                    ? "PDF này có trang cần nhận dạng chữ. Chọn thử lại để tiếp tục xử lý bằng OCR cục bộ."
                    : book.extraction_status === "needs_review"
                    ? "Có cảnh báo bố cục từ bản gốc. Bạn có thể xem cảnh báo hoặc xác nhận tiếp tục xử lý."
                    : (book.extraction_status === "failed" || book.status === "failed")
                    ? (ingestion?.error_code === "index_unavailable"
                        ? "Không thể cập nhật chỉ mục tìm kiếm (Qdrant đang bận hoặc chưa sẵn sàng). Hãy đảm bảo worker chạy bình thường rồi tải lại hoặc thử lại."
                        : ingestion?.error_code === "storage_unavailable"
                        ? "Không thể truy cập kho lưu trữ tệp trong lúc xử lý. Vui lòng thử lại sau."
                        : "Quá trình xử lý sách gặp sự cố. Bạn có thể bấm Thử lại hoặc xóa sách để tải lên lại.")
                    : "Hệ thống đang chuẩn bị nội dung và chỉ mục tìm kiếm."}
                </p>
                <button className="button quiet" onClick={() => void act(async () => { const rows = await api<IngestionJob[]>(`/ingestion/jobs?book_id=${bookId}`); setIngestion(rows[0] || null); })}>
                  Kiểm tra tiến độ
                </button>
                {ingestion && (
                  <p>
                    {ingestion.expected_sections > 0 && <>{ingestion.processed_sections}/{ingestion.expected_sections} {ingestion.source_format === "pdf" ? "trang" : "phần"} đã xử lý · </>}
                    {ingestion.status === "running" ? ingestionStageName(ingestion.stage) : statusName(ingestion.status)}
                  </p>
                )}
              </div>
            )}
            {ingestion && (
              <div className="actions" style={{ marginBottom: 30 }}>
                {["failed", "ocr_required"].includes(ingestion.status) && (
                  <button className="button secondary" disabled={busy} onClick={() => void act(() => api(`/ingestion/jobs/${ingestion.id}/retry`, { method: "POST" }))}>
                    {ingestion.status === "ocr_required" ? "Thử lại với OCR" : "Thử lại"}
                  </button>
                )}
                {ingestion.status === "needs_review" && review?.review_eligible && (
                  <button
                    className="button secondary"
                    disabled={busy}
                    onClick={() => void act(() => api(`/ingestion/jobs/${ingestion.id}/accept-review`, json({ reason: "Đã kiểm tra bản gốc và xác nhận tiếp tục xử lý" })))}
                  >
                    Xác nhận giữ bản gốc &amp; tiếp tục
                  </button>
                )}
                {ingestion.status === "needs_review" && book?.source_format === "pdf" && (
                  <button className="button quiet" disabled={busy}
                    onClick={() => void act(() => api(`/ingestion/books/${bookId}/reprocess`, { method: "POST" }))}>
                    Tạo bản nguồn để kiểm tra
                  </button>
                )}
                {!["ready", "failed", "canceled", "ocr_required"].includes(ingestion.status) && (
                  <button className="button quiet" disabled={busy} onClick={() => void act(() => api(`/ingestion/jobs/${ingestion.id}/cancel`, { method: "POST" }))}>
                    Hủy xử lý
                  </button>
                )}
              </div>
            )}
            {tab === "read" && (
              <section className="section" id="reader">
                {!chapters.length ? (
                  <p className="muted">Các chương sẽ hiển thị sau khi quá trình xử lý sách hoàn tất.</p>
                ) : readerNeedsPreparation ? (
                  <div className="panel">
                    <h3>Chuẩn bị sách TXT để đọc</h3>
                    <p className="muted">Tệp tải lên trước đây cần lưu tách chương một lần trước khi mở trình đọc song ngữ.</p>
                    <button
                      className="button"
                      disabled={busy}
                      onClick={() => void act(async () => {
                        const rows = await api<Chapter[]>(`/translation/books/${bookId}/chapters/materialize`, { method: "POST" });
                        setChapters(rows);
                        setChapterId(rows[0]?.id || "");
                        setReaderNeedsPreparation(false);
                      })}
                    >
                      Chuẩn bị chương
                    </button>
                  </div>
                ) : null}
              </section>
            )}
          </main>
        )}
      </div>
    </div>
  );
}
