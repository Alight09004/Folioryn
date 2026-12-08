"use client";

import Link from "next/link";
import BrandMark from "@/components/BrandMark";
import { ingestionWarningLabel } from "@/lib/ingestionWarnings";
import { useRouter } from "next/navigation";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, json, ApiError } from "@/lib/api";
import type { Book, Chapter, ReaderPage, TranslationJob, IngestionJob, Glossary, Character, Proposal, SearchHit, ChatAnswer } from "@/lib/types";

type Tab = "read" | "translation" | "memory" | "search" | "chat";
type Conversation = { id: string; book_id: string; title: string };
type Message = { id?: string; role: string; content: string; citations?: SearchHit[] };

const sourceLocation = (locator: Record<string, unknown> | null | undefined) => {
  if (!locator) return "Đoạn gốc";
  if (typeof locator.page_start === "number" && typeof locator.page_end === "number")
    return `Trang ${locator.page_start}–${locator.page_end}`;
  if (typeof locator.page === "number") return `Trang ${locator.page}`;
  return "Đoạn gốc";
};
const chapterRole = (role: string | undefined) => ({cover: "Bìa", contents: "Mục lục", front_matter: "Phần đầu sách", back_matter: "Phần cuối sách", appendix: "Phụ lục"}[role || ""] || "");
const TARGET_LANGUAGE = "Vietnamese"; // Existing backend and revision identifier.
const ingestionStageName = (stage: string) => ({upload: "Đang tải lên", parse: "Đang trích xuất và nhận dạng chữ", index: "Đang chuẩn bị tìm kiếm", verify: "Đang kiểm tra nội dung", complete: "Đã xử lý xong"}[stage] || "Đang xử lý");
const languageName = (code: string | null | undefined) => ({en: "English", vi: "Tiếng Việt", mul: "Nhiều ngôn ngữ", und: "Chưa xác định"}[code || "und"] || code || "Chưa xác định");
const statusName = (status: string) => ({ready: "Sẵn sàng đọc", complete: "Trích xuất xong", processing: "Đang xử lý", indexing: "Đang lập chỉ mục", failed: "Xử lý thất bại", needs_review: "Cần kiểm tra nội dung", ocr_required: "Cần nhận dạng chữ", incomplete: "Nội dung chưa đầy đủ", queued: "Đang chờ", running: "Đang dịch", completed: "Đã dịch xong", paused: "Đã tạm dừng", waiting_retry: "Đang chờ thử lại", canceled: "Đã hủy", budget_exhausted: "Đã hết hạn mức"}[status] || "Cần kiểm tra trạng thái");

function translationErrorLabel(job: TranslationJob): string {
  const detail = job.error_detail;
  if (detail === "locked_term_missing" || job.error_code === "locked_term_missing") return "Bản dịch chưa tuân thủ thuật ngữ đã duyệt. Cần kiểm tra trước khi tiếp tục.";
  if (detail === "suspicious_length") return "Một đoạn dịch có vẻ quá ngắn hoặc quá dài so với nguyên tác. Hệ thống chưa chấp nhận đoạn này.";
  if (job.error_code === "invalid_output") {
    if (detail === "invalid_json" || detail === "schema_mismatch") return "Mô hình trả bản dịch sai định dạng. Hệ thống đã thử với đoạn ngắn hơn nhưng chưa thành công.";
    if (["missing_unit_ids", "unexpected_unit_ids", "duplicate_unit_ids", "wrong_unit_order"].includes(detail || "")) return "Các đoạn dịch không khớp đoạn gốc nên chưa được lưu.";
    if (detail === "empty_translation") return "Mô hình chưa trả đủ nội dung dịch; đoạn gốc vẫn được giữ nguyên.";
    return "Bản dịch trả về chưa hợp lệ. Chưa có đoạn nào sai được lưu.";
  }
  if (job.error_code === "rate_limit") return "Dịch vụ đang giới hạn yêu cầu. Hệ thống sẽ chờ trước khi thử lại.";
  if (job.error_code === "quota_exhausted") return "Gemini đã hết hạn mức hiện tại. Bạn có thể chờ hoặc chuyển sang Ollama khi được đề nghị.";
  if (job.error_code === "context_window") return "Đoạn này vượt khả năng xử lý của mô hình hiện tại. Cần chia nhỏ nội dung hoặc thay cấu hình.";
  if (job.error_code === "retry_limit") return "Đã thử lại nhiều lần nhưng đoạn dịch vẫn chưa hợp lệ. Hãy kiểm tra mô hình trước khi thử tiếp.";
  if (job.error_code === "provider_unavailable" || job.error_code === "timeout_or_connection") return "Dịch vụ dịch tạm thời không phản hồi. Tiến trình đã lưu vẫn an toàn.";
  if (job.error_code === "budget_exhausted" || job.error_code === "user_budget_exhausted") return "Đã đạt giới hạn sử dụng. Không thể tự động tiếp tục.";
  if (job.error_code === "provider_auth") return "Dịch vụ dịch chưa được cấu hình hợp lệ. Vui lòng liên hệ người quản trị.";
  if (job.error_code === "source_changed" || job.error_code === "job_configuration") return "Nội dung hoặc cấu hình dịch cần được kiểm tra trước khi tiếp tục.";
  return "Bản dịch chưa thể tiếp tục. Các đoạn đã hoàn thành vẫn được lưu.";
}

function TranslationJobCard({job, busy, act}: {job: TranslationJob; busy: boolean; act: (action: () => Promise<unknown>) => Promise<void>}) {
  const proposal = job.provider === "gemini" && job.status === "awaiting_fallback_approval" ? job.fallback_proposal : null;
  const providerName = job.provider === "gemini" ? "Gemini" : job.provider === "ollama" ? "Ollama" : "Dịch vụ dịch";
  return <article className="record">
    <div className="actions"><strong>Tiếng Việt</strong><span className="badge">{job.status === "awaiting_fallback_approval" ? "Đang chờ bạn chọn" : statusName(job.status)}</span></div>
    <progress className="progress" max={Math.max(1, job.total_units)} value={job.completed_units} aria-label={`Đã dịch ${job.completed_units} trong ${job.total_units} đoạn`} />
    <p className="small muted">Đã dịch {job.completed_units}/{job.total_units} đoạn · {providerName}{job.provider === "ollama" ? ` (${job.model})` : ""}</p>
    {job.provider_history?.some(segment => segment.provider === "gemini") && job.provider_history?.some(segment => segment.provider === "ollama") && <p className="small muted">Các đoạn trước được dịch bằng Gemini; các đoạn tiếp theo dùng Ollama.</p>}
    <p className="small muted">Còn {job.remaining_requests ?? Math.max(0, job.max_requests-job.requests_used)} lượt yêu cầu · {job.remaining_tokens ?? Math.max(0, job.max_tokens-job.tokens_used)} token trong hạn mức</p>
    <p className="small muted">Đã đặt trước {job.tokens_used} token · Nhà cung cấp xác nhận {job.reported_tokens ?? 0} token{job.unknown_reserved_tokens ? ` · ${job.unknown_reserved_tokens} token chưa đối soát` : ""}</p>
    {(job.max_cost_microusd ?? 0) > 0 && <p className="small muted">Chi phí Gemini dự tính đã dành ${((job.cost_used_microusd ?? 0)/1_000_000).toFixed(2)} / ${((job.max_cost_microusd ?? 0)/1_000_000).toFixed(2)} giới hạn.</p>}
    {job.error_code && <p role="status" className="status error">{translationErrorLabel(job)}</p>}
    {job.status === "waiting_retry" && job.next_attempt_at && <p className="small muted">Dự kiến thử lại sau {new Date(job.next_attempt_at).toLocaleString("vi-VN")}.</p>}
    {proposal && <div className="status"><p>Gemini chưa thể tiếp tục. Bạn có thể chờ Gemini hoặc tiếp tục các đoạn còn lại bằng Ollama. Các đoạn đã dịch vẫn được giữ nguyên.</p>
      <div className="actions"><button className="button" disabled={busy} onClick={() => void act(() => api(`/translation/jobs/${job.id}/fallback/${proposal.id}`, json({decision:"approve"})))}>Chuyển sang Ollama</button>
      <button className="button quiet" disabled={busy} onClick={() => void act(() => api(`/translation/jobs/${job.id}/fallback/${proposal.id}`, json({decision:"decline"})))}>Chờ Gemini</button></div></div>}
    <div className="actions">
      {["queued", "running", "waiting_retry"].includes(job.status) && <button className="button quiet" disabled={busy} onClick={() => void act(() => api(`/translation/jobs/${job.id}/pause`, {method:"POST"}))}>Tạm dừng</button>}
      {job.status === "paused" && <button className="button quiet" disabled={busy} onClick={() => void act(() => api(`/translation/jobs/${job.id}/resume`, {method:"POST"}))}>Tiếp tục</button>}
      {job.status === "failed" && job.retry_eligible && <button className="button quiet" disabled={busy} onClick={() => void act(() => api(`/translation/jobs/${job.id}/retry`, {method:"POST"}))}>Thử lại</button>}
      {!(["completed", "canceled"].includes(job.status)) && <button className="button quiet" disabled={busy} onClick={() => void act(() => api(`/translation/jobs/${job.id}/cancel`, {method:"POST"}))}>Hủy</button>}
    </div>
  </article>;
}

export default function BookWorkspace({ bookId }: { bookId: string }) {
  const router = useRouter();
  const [book, setBook] = useState<Book | null>(null);
  const [ingestion, setIngestion] = useState<IngestionJob | null>(null);
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [chapterId, setChapterId] = useState("");
  const [reader, setReader] = useState<ReaderPage | null>(null);
  const [readerNeedsPreparation, setReaderNeedsPreparation] = useState(false);
  const [offset, setOffset] = useState(0);
  const [jobs, setJobs] = useState<TranslationJob[]>([]);
  const [glossary, setGlossary] = useState<Glossary[]>([]);
  const [characters, setCharacters] = useState<Character[]>([]);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [tab, setTab] = useState<Tab>("read");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [term, setTerm] = useState(""); const [translation, setTranslation] = useState("");
  const [name, setName] = useState(""); const [factKind, setFactKind] = useState("pronoun"); const [factKey, setFactKey] = useState(""); const [factValue, setFactValue] = useState("");
  const [query, setQuery] = useState(""); const [hits, setHits] = useState<SearchHit[]>([]);
  const [citation, setCitation] = useState<{text: string; locator: Record<string, unknown> | null; chapter_id: string; unit_id: string; ordinal: number} | null>(null);
  const [question, setQuestion] = useState(""); const [messages, setMessages] = useState<Message[]>([]);
  const [conversationId, setConversationId] = useState("");

  const refresh = useCallback(async () => {
    try {
      const item = await api<Book>(`/storage/books/${bookId}`);
      setBook(item);
      const ingestions = await api<IngestionJob[]>(`/ingestion/jobs?book_id=${bookId}`).catch(() => [] as IngestionJob[]);
      setIngestion(ingestions[0] || null);
      if (item.status !== "ready") { setChapters([]); setJobs([]); setError(""); return; }
      const [rows, runs] = await Promise.all([
        api<Chapter[]>(`/translation/books/${bookId}/chapters`),
        api<TranslationJob[]>(`/translation/books/${bookId}/jobs`),
      ]);
      setChapters(rows); setJobs(runs); setChapterId(current => current || rows[0]?.id || "");
      const conversations = await api<Conversation[]>(`/chat/conversations?book_id=${bookId}`);
      if (conversations[0]) setConversationId(current => current || conversations[0].id);
      setError("");
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 401) { router.replace("/login"); return; }
      setError(reason instanceof Error ? reason.message : "Could not open this book.");
    }
  }, [bookId, router]);

  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    if (!chapterId) return;
    api<ReaderPage>(`/translation/books/${bookId}/chapters/${chapterId}/reader?target_language=${encodeURIComponent(TARGET_LANGUAGE)}&offset=${offset}&limit=50`)
      .then(value => { setReader(value); setReaderNeedsPreparation(false); })
      .catch(reason => { setReader(null); if (reason instanceof ApiError && reason.status === 404) setReaderNeedsPreparation(true); else setError(reason instanceof Error ? reason.message : "Reader unavailable."); });
  }, [bookId, chapterId, offset, jobs]);
  useEffect(() => {
    if (tab !== "memory") return;
    Promise.all([
      api<Glossary[]>(`/translation/books/${bookId}/glossary`),
      api<Character[]>(`/translation/books/${bookId}/characters`),
      ...jobs.slice(0, 1).map(job => api<Proposal[]>(`/translation/jobs/${job.id}/proposals`)),
    ]).then(([g, c, p]) => { setGlossary(g); setCharacters(c); setProposals(p || []); })
      .catch(reason => setError(reason instanceof Error ? reason.message : "Memory unavailable."));
  }, [tab, bookId, jobs]);
  useEffect(() => {
    if (!conversationId || tab !== "chat") return;
    api<Message[]>(`/chat/conversations/${conversationId}/messages`).then(setMessages).catch(() => setMessages([]));
  }, [conversationId, tab]);
  useEffect(() => {
    if (!book || book.status === "ready" || ["failed", "ocr_required", "needs_review", "incomplete", "canceled"].includes(book.extraction_status || book.status)) return;
    const timer = setInterval(() => void refresh(), 5000); return () => clearInterval(timer);
  }, [book, refresh]);
  useEffect(() => {
    if (!jobs.some(job => !["completed", "failed", "canceled", "paused", "budget_exhausted", "awaiting_fallback_approval"].includes(job.status))) return;
    const timer = setInterval(() => void refresh(), 5000); return () => clearInterval(timer);
  }, [jobs, refresh]);

  async function act(action: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await action(); await refresh(); }
    catch (reason) {
      const message = reason instanceof Error ? reason.message : "Không thể hoàn tất thao tác.";
      setError(message.includes("Gemini translation is not configured") || message.includes("Gemini translation pricing is not configured")
        ? "Gemini chưa được cấu hình đủ để dịch. Vui lòng liên hệ người quản trị."
        : message.includes("Local Ollama model is unavailable")
        ? "Ollama chưa sẵn sàng hoặc không đáp ứng định dạng dịch. Hãy thử lại khi mô hình đã sẵn sàng."
        : message.includes("Fallback proposal is no longer valid")
        ? "Lựa chọn chuyển dịch đã hết hiệu lực. Trang sẽ cập nhật trạng thái mới."
        : message);
    }
    finally { setBusy(false); }
  }
  async function createJob(event: FormEvent) {
    event.preventDefault();
    await act(() => api(`/translation/books/${bookId}/jobs`, json({target_language: TARGET_LANGUAGE, max_requests: 100, max_tokens: 200000, max_cost_microusd: 500000, max_batch_units: 4, max_attempts: 3})));
  }
  async function saveGlossary(event: FormEvent) {
    event.preventDefault();
    await act(async () => { await api(`/translation/books/${bookId}/glossary`, json({ source_term: term, translation, target_language: TARGET_LANGUAGE, locked: true, approval: "approved", provenance: "user" })); setTerm(""); setTranslation(""); setTab("read"); setTab("memory"); });
  }
  async function saveCharacter(event: FormEvent) {
    event.preventDefault();
    await act(async () => { await api(`/translation/books/${bookId}/characters`, json({ character_name: name, fact_kind: factKind, fact_key: factKey || factKind, fact_value: factValue, approval: "approved", provenance: "user" })); setName(""); setFactKey(""); setFactValue(""); setTab("read"); setTab("memory"); });
  }
  async function search(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError("");
    try { const result = await api<{results: SearchHit[]}>(`/books/search?q=${encodeURIComponent(query)}&book_id=${bookId}`); setHits(result.results); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Search failed."); }
    finally { setBusy(false); }
  }
  async function ask(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError("");
    try {
      let id = conversationId;
      if (!id) { const created = await api<Conversation>("/chat/conversations", json({book_id: bookId, title: question.slice(0, 80)})); id = created.id; setConversationId(id); }
      const prompt = question; setQuestion("");
      const answer = await api<ChatAnswer>("/chat/ask", json({book_id: bookId, question: prompt, conversation_id: id}));
      setMessages(current => [...current, {role: "user", content: prompt}, {role: "assistant", content: answer.answer, citations: answer.citations}]);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Question failed."); }
    finally { setBusy(false); }
  }

  async function openSource(event: React.MouseEvent<HTMLAnchorElement>, hit: SearchHit) {
    event.preventDefault(); setError("");
    if (!hit.chapter_id) { setError("This legacy citation has no chapter anchor."); return; }
    if (!hit.canonical_version || hit.canonical_version === book?.canonical_version) {
      setChapterId(hit.chapter_id); setOffset(0);
    }
    if (hit.canonical_version && typeof hit.source_start === "number" && typeof hit.source_end === "number") {
      try {
        const passage = await api<{text: string; locator: Record<string, unknown> | null; chapter_id: string; source_start: number; source_end: number}>(`/ingestion/books/${bookId}/source-span?canonical_version=${encodeURIComponent(hit.canonical_version)}&start=${hit.source_start}&end=${hit.source_end}`);
        setCitation({text: passage.text, locator: passage.locator, chapter_id: passage.chapter_id, unit_id: "", ordinal: 0});
        setTab("read"); window.scrollTo({top: 0, behavior: "smooth"});
        return;
      } catch (reason) { setError(reason instanceof Error ? reason.message : "Không mở được đoạn nguồn."); return; }
    }
    const unitId = hit.source_unit_ids?.[0];
    if (unitId) {
      try {
        const passage = await api<{text: string; locator: Record<string, unknown> | null; chapter_id: string; unit_id: string; ordinal: number}>(`/ingestion/books/${bookId}/units/${unitId}/source`);
        setCitation(passage);
        setOffset(Math.floor(Math.max(0, passage.ordinal - 1) / 50) * 50);
      }
      catch (reason) { setCitation(null); setError(reason instanceof Error ? reason.message : "Source passage unavailable."); }
    } else setCitation(null);
    setTab("read"); window.scrollTo({top: 0, behavior: "smooth"});
  }

  const sourceLink = (_hit: SearchHit) => "#reader";
  return <div className="shell">
    <header className="topbar"><BrandMark href="/library" /><nav className="topnav"><Link href="/library">Your library</Link></nav></header>
    <main>
      <div className="workspace-head"><p className="eyebrow">Your private book</p><h1>{book?.title || book?.filename || "Opening book…"}</h1><p className="muted">{languageName(book?.source_language)} - {book?.filename} {book?.source_format ? `· ${book.source_format.toUpperCase()}` : ""}</p>{book && <span className="badge">{statusName(book.status === "ready" ? "ready" : (book.extraction_status || book.status))}</span>}</div>
      {error && <p className="status error" role="alert">{error}</p>}
      {ingestion && ingestion.status === "needs_review" && ingestion.warnings.length > 0 && <div className="status" role="status"><strong>Cần đối chiếu bản gốc</strong><ul>{ingestion.warnings.slice(0, 8).map((warning, index) => <li key={`${warning}-${index}`}>{ingestionWarningLabel(warning)}</li>)}</ul>{ingestion.warnings.length > 8 && <p>Còn {ingestion.warnings.length - 8} cảnh báo khác.</p>}</div>}
      {book && !["ready"].includes(book.status) && <div className="status"><strong>{statusName(book.extraction_status || book.status)}</strong><p className="small">{book.extraction_status === "ocr_required" ? "PDF này có trang cần nhận dạng chữ. Chọn thử lại để tiếp tục xử lý bằng OCR cục bộ." : book.extraction_status === "needs_review" ? "Kiểm tra bản gốc và các cảnh báo trích xuất trước khi chấp nhận." : "Hệ thống đang chuẩn bị nội dung và chỉ mục tìm kiếm."}</p><button className="button quiet" onClick={() => void act(async () => { const rows = await api<IngestionJob[]>(`/ingestion/jobs?book_id=${bookId}`); setIngestion(rows[0] || null); })}>Check processing</button>{ingestion && <p>{ingestion.expected_sections > 0 && <>{ingestion.processed_sections}/{ingestion.expected_sections} {ingestion.source_format === "pdf" ? "trang" : "phần"} đã xử lý · </>}{ingestion.status === "running" ? ingestionStageName(ingestion.stage) : statusName(ingestion.status)}</p>}</div>}
      {ingestion && <div className="actions" style={{marginBottom: 30}}>{["failed", "ocr_required"].includes(ingestion.status) && <button className="button secondary" disabled={busy} onClick={() => void act(() => api(`/ingestion/jobs/${ingestion.id}/retry`, {method:"POST"}))}>{ingestion.status === "ocr_required" ? "Thử lại với OCR" : "Thử lại"}</button>}{ingestion.status === "needs_review" && <button className="button secondary" disabled={busy} onClick={() => { const reason = prompt("Describe the source pages you reviewed before accepting extraction warnings"); if (reason && reason.trim().length >= 10) void act(() => api(`/ingestion/jobs/${ingestion.id}/accept-review`, json({reason}))); }}>Accept after source review</button>}{!["ready", "failed", "canceled", "ocr_required"].includes(ingestion.status) && <button className="button quiet" disabled={busy} onClick={() => void act(() => api(`/ingestion/jobs/${ingestion.id}/cancel`, {method:"POST"}))}>Cancel ingestion</button>}</div>}
      <div role="tablist" aria-label="Book workspace" className="tabs">{(["read", "translation", "memory", "search", "chat"] as Tab[]).map(value => <button key={value} role="tab" aria-selected={tab === value} onClick={() => setTab(value)}>{value === "read" ? "Reader" : value === "translation" ? "Translation" : value === "memory" ? "Memory" : value === "search" ? "Search" : "Ask"}</button>)}</div>
      {tab === "read" && <section className="section" id="reader"><div className="section-head"><div><p className="eyebrow">Parallel reading</p><h2>Original & Tiếng Việt</h2></div><div className="actions"><label htmlFor="chapter-choice">Phần sách</label><select id="chapter-choice" value={chapterId} onChange={event => { setChapterId(event.target.value); setOffset(0); setCitation(null); }}>{chapters.map(chapter => <option key={chapter.id} value={chapter.id}>{chapterRole(chapter.document_role) ? `${chapterRole(chapter.document_role)} · ` : ""}{chapter.title.startsWith("Section ") ? "Phần chưa đặt tên" : chapter.title}</option>)}</select></div></div>{chapters.find(chapter => chapter.id === chapterId)?.structure_confidence === "unverified" && <p className="small muted">Ranh giới phần này được suy ra từ văn bản và chưa được đối chiếu với bản gốc.</p>}
        {citation && <aside className="panel" aria-label="Verified source passage" style={{marginBottom: 28}}><p className="eyebrow">Verified source passage</p><blockquote className="reading-text">{citation.text}</blockquote><p className="small muted">{sourceLocation(citation.locator)}</p></aside>}
        {!chapters.length ? <p className="muted">Chapters will appear when ingestion completes.</p> : readerNeedsPreparation ? <div className="panel"><h3>Prepare this TXT book for reading</h3><p className="muted">This older upload needs its chapter passages saved once before the parallel reader can open it.</p><button className="button" disabled={busy} onClick={() => void act(async () => { const rows = await api<Chapter[]>(`/translation/books/${bookId}/chapters/materialize`, {method:"POST"}); setChapters(rows); setChapterId(rows[0]?.id || ""); setReaderNeedsPreparation(false); })}>Prepare chapters</button></div> : reader && <><div className="reading-grid"><div className="reading-head">Original - {languageName(book?.source_language)}</div><div className="reading-head">Bản dịch - Tiếng Việt</div>{reader.units.map(unit => <div className="reading-grid-row" key={unit.unit_id} style={{display:"contents"}}><div className="reading-cell" id={`unit-${unit.unit_id}`}><p className="unit-meta">Passage {unit.ordinal}</p><div className="reading-text">{unit.original}</div></div><div className="reading-cell"><p className="unit-meta">{unit.revision ? `Revision ${unit.revision} · ${unit.provider}` : "Awaiting translation"}</p><div className="reading-text">{unit.translated || "—"}</div></div></div>)}</div><div className="actions" style={{marginTop: 24}}><button className="button quiet" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 50))}>Previous passages</button><span className="small muted">{offset + 1}–{Math.min(offset + 50, reader.total_units)} of {reader.total_units}</span><button className="button quiet" disabled={offset + 50 >= reader.total_units} onClick={() => setOffset(offset + 50)}>Next passages</button></div></>}
      </section>}
      {tab === "translation" && <section className="section"><div className="section-head"><div><p className="eyebrow">Long-form work</p><h2>Translation jobs</h2></div></div><form className="actions" onSubmit={createJob}><button className="button" disabled={busy || !chapters.length || book?.source_language === "vi" || jobs.some(job => ["queued", "running", "waiting_retry", "paused", "awaiting_fallback_approval"].includes(job.status))} type="submit">Dịch sang Tiếng Việt</button></form><p className="small muted">Chọn bắt đầu dịch khi bạn đã sẵn sàng. Tiến trình được lưu để tiếp tục sau khi gián đoạn.</p>{book?.source_language === "vi" && <p className="status">Sách đã bằng tiếng Việt, không cần tạo bản dịch mới.</p>}{jobs.length === 0 && <p className="status">Chưa có bản dịch. Bạn có thể bắt đầu khi sẵn sàng.</p>}{jobs.map(job => <TranslationJobCard key={job.id} job={job} busy={busy} act={act} />)}</section>}
      {tab === "memory" && <section className="section"><div className="section-head"><div><p className="eyebrow">Continuity</p><h2>Memory & review</h2></div></div><div className="split"><div><h3>Glossary</h3>{glossary.map(item => <div className="record" key={item.id}><strong>{item.source_term}</strong> → {item.translation} <span className="badge">{item.approval}</span><button className="button quiet" onClick={() => { const next = prompt("Approved translation", item.translation); if (next) void act(() => api(`/translation/books/${bookId}/glossary/${item.id}`, {method:"PUT", body: JSON.stringify({translation: next, locked:true, approval:"approved", provenance:"user"})})); }}>Edit</button></div>)}<form onSubmit={saveGlossary} className="panel"><h3>Add approved term</h3><div className="field"><label htmlFor="term">Original term</label><input id="term" required value={term} onChange={event => setTerm(event.target.value)} /></div><div className="field"><label htmlFor="translation">Translation</label><input id="translation" required value={translation} onChange={event => setTranslation(event.target.value)} /></div><button className="button" disabled={busy}>Save term</button></form></div><div><h3>Characters</h3>{characters.map(item => <div className="record" key={item.id}><strong>{item.character_name}</strong> · {item.fact_kind}: {item.fact_value} <span className="badge">{item.approval}</span><button className="button quiet" onClick={() => { const next = prompt("Corrected fact", item.fact_value); if (next) void act(() => api(`/translation/books/${bookId}/characters/${item.id}`, {method:"PUT", body: JSON.stringify({fact_value:next, valid_until:null, approval:"approved", provenance:"user"})})); }}>Edit</button></div>)}<form onSubmit={saveCharacter} className="panel"><h3>Add approved fact</h3><div className="field"><label htmlFor="character-name">Name</label><input id="character-name" required value={name} onChange={event => setName(event.target.value)} /></div><div className="field"><label htmlFor="fact-kind">Fact type</label><select id="fact-kind" value={factKind} onChange={event => setFactKind(event.target.value)}>{["pronoun", "relationship", "alias", "address", "attribute"].map(kind => <option key={kind}>{kind}</option>)}</select></div><div className="field"><label htmlFor="fact-key">Context or relationship key</label><input id="fact-key" value={factKey} onChange={event => setFactKey(event.target.value)} /></div><div className="field"><label htmlFor="fact-value">Rule</label><input id="fact-value" required value={factValue} onChange={event => setFactValue(event.target.value)} /></div><button className="button" disabled={busy}>Save fact</button></form></div></div><h3 style={{marginTop: 48}}>AI suggestions</h3>{proposals.length === 0 ? <p className="muted">No proposals to review.</p> : proposals.map(item => <div className="record" key={item.id}><strong>{item.kind}</strong> <span className="badge">{item.status}</span><p className="small">{JSON.stringify(item.payload)}</p>{item.status === "suggested" && <div className="actions">{(["approve", "reject"] as const).map(decision => <button key={decision} className="button quiet" disabled={busy} onClick={() => void act(() => api(`/translation/jobs/${jobs[0].id}/proposals/${item.id}/review`, json({decision, provenance:"user"})))}>{decision}</button>)}</div>}</div>)}</section>}
      {tab === "search" && <section className="section"><p className="eyebrow">Within this book</p><h2>Search passages</h2><form className="actions" onSubmit={search}><label className="sr-only" htmlFor="search-query">Search text</label><input id="search-query" className="search-input" style={{maxWidth: 480}} minLength={2} required placeholder="A phrase, name, or idea" value={query} onChange={event => setQuery(event.target.value)} /><button className="button" disabled={busy}>Search</button></form>{hits.map((hit, index) => <article className="quote-result" key={`${hit.book_id}-${index}`}><blockquote>{hit.text}</blockquote><p className="small muted">Source: {hit.filename}</p><a href={sourceLink(hit)} onClick={event => void openSource(event, hit)}>Open source chapter</a></article>)}{query && !busy && hits.length === 0 && <p className="muted" style={{marginTop: 20}}>No matching passages yet.</p>}</section>}
      {tab === "chat" && <section className="section"><p className="eyebrow">Grounded in your book</p><h2>Ask about this book</h2><p className="muted">Answers cite indexed passages. Review source text before relying on an answer.</p><div className="chat-history" aria-live="polite">{messages.map((message, index) => <article className={`chat-bubble ${message.role}`} key={message.id || index}><strong>{message.role === "user" ? "You" : "Folioryn"}</strong><p>{message.content}</p>{message.citations?.map((hit, i) => <a key={i} href={sourceLink(hit)} onClick={event => void openSource(event, hit)}>Source {i + 1}: {hit.filename}</a>)}</article>)}</div><form onSubmit={ask}><div className="field"><label htmlFor="chat-question">Your question</label><textarea id="chat-question" minLength={3} maxLength={1000} required value={question} onChange={event => setQuestion(event.target.value)} /></div><button className="button" disabled={busy}>Ask with citations</button></form></section>}
    </main><footer className="footer"><Link href="/library">← Back to your library</Link></footer>
  </div>;
}
