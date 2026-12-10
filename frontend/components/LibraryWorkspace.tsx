"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import WorkspaceSidebar from "@/components/WorkspaceSidebar";
import LibraryGuideTour from "@/components/LibraryGuideTour";
import { api, ApiError } from "@/lib/api";
import type { Book, IngestionJob, Profile } from "@/lib/types";

const formats = ".txt,.epub,.pdf,.docx";
const ingestionStageName = (stage: string) => ({
  upload: "Đang tải lên",
  parse: "Đang trích xuất và nhận dạng chữ",
  index: "Đang chuẩn bị tìm kiếm",
  verify: "Đang kiểm tra nội dung",
  complete: "Đã xử lý xong",
}[stage] || "Đang xử lý");

const sourceName = (code: string | null) => ({
  en: "English",
  vi: "Tiếng Việt",
  ja: "Tiếng Nhật",
  fr: "Tiếng Pháp",
  de: "Tiếng Đức",
  zh: "Tiếng Trung",
  mul: "Nhiều ngôn ngữ",
  und: "Chưa xác định",
}[code || "und"] || code || "Chưa xác định");

const progressName = (status: string) => ({
  ready: "Sẵn sàng đọc",
  complete: "Trích xuất xong",
  processing: "Đang xử lý",
  queued: "Đang chờ",
  receiving: "Đang tải lên",
  running: "Đang xử lý",
  needs_review: "Cần kiểm tra nội dung",
  ocr_required: "Cần nhận dạng chữ",
  incomplete: "Nội dung chưa đầy đủ",
  failed: "Xử lý thất bại",
  canceled: "Đã hủy",
}[status] || "Đang xử lý");

const warningName = (code: string) => ({
  source_language_insufficient_text: "Chưa đủ chữ để xác định ngôn ngữ nguồn.",
  source_language_low_confidence: "Chưa thể xác định chắc chắn ngôn ngữ nguồn.",
  source_language_mixed: "Sách có thể chứa nhiều ngôn ngữ.",
  source_language_metadata_conflict: "Ngôn ngữ ghi trong file khác với nội dung được trích xuất.",
}[code] || "Có cảnh báo trích xuất; hãy kiểm tra bản gốc.");

function statusTone(status: string): "success" | "warning" | "error" | "subtle" {
  if (status === "ready" || status === "complete") return "success";
  if (["processing", "queued", "receiving", "running", "needs_review", "ocr_required", "incomplete"].includes(status)) return "warning";
  if (status === "failed" || status === "canceled") return "error";
  return "subtle";
}

function coverTone(code: string | null): "sepia" | "blue" | "elevated" {
  if (code === "en" || code === "fr") return "sepia";
  if (code === "vi" || code === "mul") return "blue";
  return "elevated";
}

export default function LibraryWorkspace() {
  const router = useRouter();
  const [profile, setProfile] = useState<Profile | null>(null);
  const [books, setBooks] = useState<Book[]>([]);
  const [jobs, setJobs] = useState<IngestionJob[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [offset, setOffset] = useState(0);

  const [searchQuery, setSearchQuery] = useState("");
  const [langFilter, setLangFilter] = useState<string>("all");
  const [viewMode, setViewMode] = useState<"grid" | "list">("grid");
  const [conversations, setConversations] = useState<{ id: string; title: string }[]>([]);
  const [showUpload, setShowUpload] = useState(false);
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [editingBook, setEditingBook] = useState<Book | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [editAuthor, setEditAuthor] = useState("");
  const [deletingBook, setDeletingBook] = useState<Book | null>(null);
  const [coverModalBook, setCoverModalBook] = useState<Book | null>(null);
  const [coverFile, setCoverFile] = useState<File | null>(null);
  const [coverPreviewUrl, setCoverPreviewUrl] = useState<string | null>(null);
  const [modalBusy, setModalBusy] = useState(false);
  const [tourOpen, setTourOpen] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const [me, rows] = await Promise.all([
        api<Profile>("/auth/me"),
        api<Book[]>(`/storage/books?offset=${offset}&limit=20`),
      ]);
      setProfile(me);
      setBooks(rows);
      setError("");
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 401) {
        router.replace("/login");
        return;
      }
      setError(reason instanceof Error ? reason.message : "Không thể tải thư viện của bạn.");
    } finally {
      setLoading(false);
    }
  }, [offset, router]);

  useEffect(() => { void refresh(); }, [refresh]);

  useEffect(() => {
    const activeBookId = books[0]?.id;
    if (!activeBookId) { setConversations([]); return; }
    api<{ id: string; title: string }[]>(`/chat/conversations?book_id=${activeBookId}`)
      .then(rows => setConversations(rows.slice(0, 3)))
      .catch(() => setConversations([]));
  }, [books]);

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        focusSearch();
      } else if (event.key === "Escape") {
        setOpenMenuId(null);
        setEditingBook(null);
        setDeletingBook(null);
        setCoverModalBook(null);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    if (!jobs.some(job => !["ready", "failed", "needs_review", "ocr_required", "incomplete", "canceled"].includes(job.status))) return;
    const timer = setInterval(async () => {
      const updated = await Promise.all(
        jobs.map(job => api<IngestionJob>(`/ingestion/jobs/${job.id}`).catch(() => job)),
      );
      setJobs(updated);
      if (updated.some(job => job.status === "ready")) void refresh();
    }, 4000);
    return () => clearInterval(timer);
  }, [jobs, refresh]);

  useEffect(() => {
    const hasActiveBook = books.some(
      b =>
        !["ready", "failed", "canceled", "ocr_required", "needs_review"].includes(b.extraction_status || b.status) ||
        b.translation_status === "queued" ||
        b.translation_status === "running",
    );
    if (!hasActiveBook) return;
    const timer = setInterval(() => void refresh(), 4000);
    return () => clearInterval(timer);
  }, [books, refresh]);

  async function upload(event: FormEvent) {
    event.preventDefault();
    if (!file) return;
    if (file.size > 25 * 1024 * 1024) {
      const sizeMb = (file.size / (1024 * 1024)).toFixed(1);
      setError(`Tệp "${file.name}" nặng ${sizeMb} MB, vượt quá giới hạn tải lên tối đa 25 MB.`);
      return;
    }
    setBusy(true);
    setError("");
    try {
      const body = new FormData();
      body.set("file", file);
      const job = await api<IngestionJob>("/ingestion/upload", { method: "POST", body });
      setJobs(current => [job, ...current]);
      setFile(null);
      const input = document.getElementById("book-file") as HTMLInputElement | null;
      if (input) input.value = "";
      await refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Tải sách lên thất bại.");
    } finally {
      setBusy(false);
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

  useEffect(() => {
    if (loading || !profile || books.length > 0 || offset > 0) return;
    const storageKey = `folioryn_library_tour_v1:${profile.id}`;
    try {
      if (window.localStorage.getItem(storageKey) !== "seen") {
        setTourOpen(true);
      }
    } catch {
      setTourOpen(true);
    }
  }, [loading, profile, books.length, offset]);

  function markTourSeen() {
    if (!profile) return;
    try {
      window.localStorage.setItem(`folioryn_library_tour_v1:${profile.id}`, "seen");
    } catch {
      // Ignore storage quota errors in restricted browsers.
    }
  }

  function closeTour() {
    markTourSeen();
    setTourOpen(false);
  }

  function finishTour() {
    markTourSeen();
    setTourOpen(false);
    focusUpload();
  }

  function openTourManual() {
    setShowUpload(true);
    setTourOpen(true);
  }

  function focusUpload() {
    setShowUpload(true);
    setTimeout(() => {
      const section = document.getElementById("upload");
      section?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      const input = document.getElementById("book-file") as HTMLInputElement | null;
      input?.focus();
    }, 30);
  }

  function focusSearch() {
    const input = document.getElementById("library-search") as HTMLInputElement | null;
    input?.scrollIntoView({ behavior: "smooth", block: "center" });
    input?.focus();
  }

  function openEditModal(book: Book) {
    setOpenMenuId(null);
    setEditingBook(book);
    setEditTitle(book.title || book.filename);
    setEditAuthor(book.author || "");
  }

  function openCoverModal(book: Book) {
    setOpenMenuId(null);
    if (coverPreviewUrl) URL.revokeObjectURL(coverPreviewUrl);
    setCoverPreviewUrl(null);
    setCoverFile(null);
    setCoverModalBook(book);
  }

  function closeCoverModal() {
    if (coverPreviewUrl) URL.revokeObjectURL(coverPreviewUrl);
    setCoverPreviewUrl(null);
    setCoverFile(null);
    setCoverModalBook(null);
  }

  function onSelectCoverFile(selected: File | null) {
    if (coverPreviewUrl) URL.revokeObjectURL(coverPreviewUrl);
    if (!selected) {
      setCoverFile(null);
      setCoverPreviewUrl(null);
      return;
    }
    if (selected.size > 5 * 1024 * 1024) {
      setError("Ảnh bìa vượt quá giới hạn 5 MB.");
      return;
    }
    setError("");
    setCoverFile(selected);
    setCoverPreviewUrl(URL.createObjectURL(selected));
  }

  async function saveBookCover(event: FormEvent) {
    event.preventDefault();
    if (!coverModalBook || !coverFile) return;
    setModalBusy(true);
    setError("");
    try {
      const body = new FormData();
      body.set("file", coverFile);
      const updated = await api<Book>(`/storage/books/${coverModalBook.id}/cover`, {
        method: "POST",
        body,
      });
      setBooks(current => current.map(item => (item.id === updated.id ? updated : item)));
      closeCoverModal();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Không thể cập nhật ảnh bìa sách.");
    } finally {
      setModalBusy(false);
    }
  }

  async function removeBookCover() {
    if (!coverModalBook) return;
    setModalBusy(true);
    setError("");
    try {
      const updated = await api<Book>(`/storage/books/${coverModalBook.id}/cover`, {
        method: "DELETE",
      });
      setBooks(current => current.map(item => (item.id === updated.id ? updated : item)));
      closeCoverModal();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Không thể xóa ảnh bìa sách.");
    } finally {
      setModalBusy(false);
    }
  }

  async function saveBookDetails(event: FormEvent) {
    event.preventDefault();
    if (!editingBook) return;
    setModalBusy(true);
    setError("");
    try {
      const updated = await api<Book>(`/storage/books/${editingBook.id}`, {
        method: "PATCH",
        body: JSON.stringify({ title: editTitle.trim(), author: editAuthor.trim() }),
      });
      setBooks(current => current.map(item => (item.id === updated.id ? updated : item)));
      setEditingBook(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Không thể cập nhật thông tin sách.");
    } finally {
      setModalBusy(false);
    }
  }

  async function confirmDeleteBook() {
    if (!deletingBook) return;
    setModalBusy(true);
    setError("");
    try {
      await api<void>(`/storage/books/${deletingBook.id}`, { method: "DELETE" });
      setBooks(current => current.filter(item => item.id !== deletingBook.id));
      setDeletingBook(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Không thể xóa sách.");
    } finally {
      setModalBusy(false);
    }
  }

  const languageCodes = useMemo(() => {
    const seen = new Set<string>();
    for (const book of books) {
      if (book.source_language) seen.add(book.source_language);
    }
    return Array.from(seen);
  }, [books]);

  const filteredBooks = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return books.filter(book => {
      if (langFilter !== "all" && (book.source_language || "und") !== langFilter) return false;
      if (!q) return true;
      const title = (book.title || book.filename).toLowerCase();
      const lang = sourceName(book.source_language).toLowerCase();
      return title.includes(q) || book.filename.toLowerCase().includes(q) || lang.includes(q);
    });
  }, [books, langFilter, searchQuery]);

  const recentBooks = books.slice(0, 2);
  const activeBook = books[0] || null;

  return (
    <div className="lib-layout">
      <WorkspaceSidebar
        activeSection="library"
        profile={profile}
        books={books}
        conversations={conversations}
        onRenameConversation={(id, title) => setConversations(cur => cur.map(c => (c.id === id ? { ...c, title } : c)))}
        onDeleteConversation={id => setConversations(cur => cur.filter(c => c.id !== id))}
        onNewChat={() => router.push(activeBook ? `/books/${activeBook.id}?tab=chat` : "/library#upload")}
        onUpload={focusUpload}
        onSearchWorkspace={focusSearch}
        onLogout={() => void logout()}
      />

      {/* Main Workspace */}
      <main className="lib-main">
        <header className="lib-topbar">
          <div className="lib-topbar-title">
            <h1>Thư viện của tôi</h1>
            <span className="lib-topbar-count">
              {books.length === 0
                ? "Thư viện trống"
                : `${books.length} sách · ${Math.max(1, languageCodes.length)} ngôn ngữ`}
            </span>
          </div>
          <div data-tour="topbar-actions" style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <button type="button" onClick={openTourManual} className="button quiet compact">
              Hướng dẫn sử dụng Folioryn
            </button>
            <button type="button" onClick={focusUpload} className="button">
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                <polyline points="14 2 14 8 20 8" />
                <line x1="12" y1="18" x2="12" y2="12" />
                <polyline points="9 15 12 12 15 15" />
              </svg>
              <span>Tải sách lên</span>
            </button>
          </div>
        </header>

        <div className="lib-content">
          {error && <p role="alert" className="status error">{error}</p>}

          {(showUpload || (books.length === 0 && offset === 0 && !loading)) && (
            <section id="upload" data-tour="upload-zone" className="lib-upload-drawer" aria-label="Tải sách lên">
              <div className="lib-upload-panel-head">
                <div>
                  <p className="eyebrow">Thêm vào kệ sách</p>
                  <h2>Tải sách lên</h2>
                </div>
                {books.length > 0 && (
                  <button type="button" className="button quiet compact" onClick={() => setShowUpload(false)}>
                    Đóng
                  </button>
                )}
              </div>
              <form className="upload-area" onSubmit={upload}>
                <label htmlFor="book-file" className="lib-upload-label">
                  Chọn tệp TXT, EPUB, PDF hoặc DOCX
                </label>
                <div className="actions" style={{ marginTop: 14 }}>
                  <input
                    id="book-file"
                    type="file"
                    accept={formats}
                    required
                    onChange={event => setFile(event.target.files?.[0] || null)}
                  />
                  <button className="button" type="submit" disabled={!file || busy}>
                    {busy ? "Đang tải lên…" : "Tải lên"}
                  </button>
                </div>
                <p className="small muted" style={{ marginTop: 14, marginBottom: 0 }}>
                  Tối đa 25 MB. Trang scan sẽ được nhận dạng chữ cục bộ khi có thể và có thể cần kiểm tra lại.
                </p>
              </form>
            </section>
          )}

          {loading ? (
            <p role="status" className="muted">Đang mở thư viện của bạn…</p>
          ) : books.length === 0 && offset === 0 ? (
            <section className="empty-library">
              <div className="empty-copy">
                <p className="eyebrow">Khởi đầu riêng tư</p>
                <h2>Kệ sách của bạn đang chờ.</h2>
                <p className="lead">
                  Mỗi tài khoản mới đều bắt đầu với thư viện trống. Hãy tải lên cuốn sách bạn sở hữu để đọc song ngữ và hỏi đáp kèm trích dẫn.
                </p>
                <a className="button" href="#upload">Thêm cuốn sách đầu tiên</a>
              </div>
              <div className="empty-visual" aria-hidden="true">
                <span>Mọi câu chuyện đều bắt đầu từ một trang giấy.</span>
              </div>
            </section>
          ) : (
            <>
              {/* Recently Opened */}
              <section aria-labelledby="recent-heading" className="lib-block">
                <h2 id="recent-heading" className="lib-block-title">Mở gần đây</h2>
                <div className="lib-recent-grid">
                  {recentBooks.map(book => {
                    const effectiveStatus = book.status === "ready" ? "ready" : (book.extraction_status || book.status);
                    const tone = statusTone(effectiveStatus);
                    const cover = coverTone(book.source_language);
                    return (
                      <article key={book.id} className="lib-recent-card">
                        <div className={`lib-cover-sm lib-cover-${cover}${book.cover_url ? " lib-cover-has-img" : ""}`} aria-hidden="true">
                          {book.cover_url ? (
                            <img src={book.cover_url} alt="" className="lib-cover-img" />
                          ) : (
                            <>
                              <span>{(book.source_language || "TXT").toUpperCase()}</span>
                              <strong>{book.title || book.filename}</strong>
                            </>
                          )}
                        </div>
                        <div className="lib-recent-info">
                          <div className="lib-recent-head">
                            <h3>{book.title || book.filename}</h3>
                            <span className="lib-lang-pill">{sourceName(book.source_language)}</span>
                          </div>
                          <p className="small muted">
                            {(book.source_format || "TXT").toUpperCase()} · {book.chapter_count > 0 ? `${book.chapter_count} chương` : "Đang phân tích"}
                          </p>
                          <span className={`lib-status-pill is-${tone}`}>{progressName(effectiveStatus)}</span>
                        </div>
                        <Link href={`/books/${book.id}`} className="button secondary compact">
                          Mở sách
                        </Link>
                      </article>
                    );
                  })}
                </div>
              </section>

              {/* Search, Filter & View Controls */}
              <section aria-label="Điều khiển thư viện" className="lib-controls">
                <div className="lib-controls-left">
                  <div className="lib-search-wrap">
                    <svg className="lib-search-icon" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                      <circle cx="11" cy="11" r="8" />
                      <line x1="21" y1="21" x2="16.65" y2="16.65" />
                    </svg>
                    <input
                      id="library-search"
                      type="search"
                      value={searchQuery}
                      onChange={e => setSearchQuery(e.target.value)}
                      placeholder="Lọc theo tên sách hoặc ngôn ngữ..."
                      className="lib-search-input"
                    />
                  </div>

                  <div className="lib-filter-group" role="group" aria-label="Lọc ngôn ngữ">
                    <button
                      type="button"
                      onClick={() => setLangFilter("all")}
                      className={`lib-filter-btn${langFilter === "all" ? " is-active" : ""}`}
                    >
                      Tất cả ({books.length})
                    </button>
                    {languageCodes.map(code => (
                      <button
                        key={code}
                        type="button"
                        onClick={() => setLangFilter(code)}
                        className={`lib-filter-btn${langFilter === code ? " is-active" : ""}`}
                      >
                        {sourceName(code)}
                      </button>
                    ))}
                  </div>
                </div>

                <div role="tablist" aria-label="Kiểu hiển thị" className="lib-view-switch">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={viewMode === "grid"}
                    onClick={() => setViewMode("grid")}
                    className={`lib-view-btn${viewMode === "grid" ? " is-active" : ""}`}
                  >
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                      <rect x="3" y="3" width="7" height="7" />
                      <rect x="14" y="3" width="7" height="7" />
                      <rect x="14" y="14" width="7" height="7" />
                      <rect x="3" y="14" width="7" height="7" />
                    </svg>
                    <span>Lưới</span>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={viewMode === "list"}
                    onClick={() => setViewMode("list")}
                    className={`lib-view-btn${viewMode === "list" ? " is-active" : ""}`}
                  >
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                      <line x1="8" y1="6" x2="21" y2="6" />
                      <line x1="8" y1="12" x2="21" y2="12" />
                      <line x1="8" y1="18" x2="21" y2="18" />
                      <line x1="3" y1="6" x2="3.01" y2="6" />
                      <line x1="3" y1="12" x2="3.01" y2="12" />
                      <line x1="3" y1="18" x2="3.01" y2="18" />
                    </svg>
                    <span>Danh sách</span>
                  </button>
                </div>
              </section>

              {/* Book Grid / List */}
              {filteredBooks.length === 0 ? (
                <p className="muted">Không tìm thấy cuốn sách nào khớp với bộ lọc hiện tại.</p>
              ) : viewMode === "grid" ? (
                <section aria-label="Danh sách sách" className="lib-grid">
                  {filteredBooks.map(book => {
                    const effectiveStatus = book.status === "ready" ? "ready" : (book.extraction_status || book.status);
                    const tone = statusTone(effectiveStatus);
                    const cover = coverTone(book.source_language);
                    const isReady = book.status === "ready";
                    const readinessPct = isReady ? 100 : effectiveStatus === "failed" ? 0 : 45;
                    const menuOpen = openMenuId === book.id;
                    return (
                      <article key={book.id} className="lib-card">
                        <div className="lib-card-top">
                          <Link href={`/books/${book.id}`} className={`lib-cover-md lib-cover-${cover}${book.cover_url ? " lib-cover-has-img" : ""}`} aria-hidden="true">
                            {book.cover_url ? (
                              <img src={book.cover_url} alt="" className="lib-cover-img" />
                            ) : (
                              <>
                                <span>{(book.source_language || "TXT").toUpperCase()}</span>
                                <div>
                                  <strong>{book.title || book.filename}</strong>
                                  <small>{(book.source_format || "TXT").toUpperCase()}</small>
                                </div>
                              </>
                            )}
                          </Link>
                          <div className="lib-card-meta">
                            <div className="lib-card-actions-head">
                              <span className="lib-lang-tag">{sourceName(book.source_language)}</span>
                              <button
                                type="button"
                                onClick={() => setOpenMenuId(menuOpen ? null : book.id)}
                                aria-label={`Thao tác cho ${book.title || book.filename}`}
                                aria-expanded={menuOpen}
                                className="lib-icon-btn"
                              >
                                <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                                  <circle cx="5" cy="12" r="2" />
                                  <circle cx="12" cy="12" r="2" />
                                  <circle cx="19" cy="12" r="2" />
                                </svg>
                              </button>
                            </div>
                            <Link href={`/books/${book.id}`} className="lib-card-title-link">
                              <h3>{book.title || book.filename}</h3>
                            </Link>
                            <p className="small muted">{book.author || book.filename}</p>
                            <span className={`lib-status-pill is-${tone}`}>
                              {progressName(effectiveStatus)}
                              {book.chapter_count > 0 ? ` · ${book.chapter_count} chương` : ""}
                            </span>
                          </div>
                        </div>

                        <div className="lib-card-progress-wrap">
                          {isReady ? (
                            <>
                              <div className="lib-card-progress-row">
                                <span className="muted">Trạng thái xử lý</span>
                                <span className="lib-text-success">Sẵn sàng 100%</span>
                              </div>
                              <div className="lib-progress-track">
                                <div className="lib-progress-fill is-success" style={{ width: "100%" }} />
                              </div>
                              <div className="lib-card-progress-row">
                                <span className="muted">Tiến trình dịch</span>
                                <span className={book.translation_status === "completed" || (book.translation_status === "failed" && (book.translation_progress ?? 0) >= 100) ? "lib-text-success" : ""}>
                                  {book.translation_status === "completed" || (book.translation_status === "failed" && (book.translation_progress ?? 0) >= 100)
                                    ? "Đã dịch 100%"
                                    : book.translation_status === "running"
                                    ? `Đang dịch ${book.translation_progress ?? 0}%`
                                    : book.translation_status === "queued"
                                    ? `Đang chờ dịch ${book.translation_progress ?? 0}%`
                                    : book.translation_status === "paused"
                                    ? `Tạm dừng ${book.translation_progress ?? 0}%`
                                    : book.translation_status === "failed"
                                    ? `Lỗi dịch (${book.translation_progress ?? 0}%)`
                                    : "Chưa dịch 0%"}
                                </span>
                              </div>
                              <div className="lib-progress-track">
                                <div
                                  className={`lib-progress-fill ${book.translation_status === "completed" || (book.translation_status === "failed" && (book.translation_progress ?? 0) >= 100) ? "is-success" : "is-active"}`}
                                  style={{ width: `${book.translation_progress ?? 0}%` }}
                                />
                              </div>
                              <div className="lib-card-progress-row">
                                <span className="muted">Dung lượng văn bản</span>
                                <span>
                                  {book.character_count > 0
                                    ? `${book.character_count.toLocaleString("vi-VN")} ký tự`
                                    : "Đang chuẩn bị"}
                                </span>
                              </div>
                            </>
                          ) : effectiveStatus === "failed" || effectiveStatus === "canceled" ? (
                            <p className="small muted" style={{ margin: 0 }}>
                              Xử lý chưa hoàn tất. Mở sách để kiểm tra chi tiết hoặc thử lại.
                            </p>
                          ) : (
                            <p className="small muted" style={{ margin: 0 }}>
                              Đang chuẩn bị cấu trúc chương và trích dẫn. Sẽ sẵn sàng trong giây lát.
                            </p>
                          )}
                        </div>

                        {menuOpen && (
                          <div className="lib-card-menu" role="menu">
                            <Link href={`/books/${book.id}?tab=read`} className="lib-card-menu-item" onClick={() => setOpenMenuId(null)}>
                              Mở trong Reader
                            </Link>
                            <Link href={`/books/${book.id}?tab=translation`} className="lib-card-menu-item" onClick={() => setOpenMenuId(null)}>
                              Dịch sang Tiếng Việt
                            </Link>
                            <Link href={`/books/${book.id}?tab=chat`} className="lib-card-menu-item" onClick={() => setOpenMenuId(null)}>
                              Hỏi AI về sách
                            </Link>
                            <div className="lib-card-menu-divider" role="separator" />
                            <button type="button" className="lib-card-menu-item" onClick={() => openEditModal(book)}>
                              Sửa thông tin sách
                            </button>
                            <button type="button" className="lib-card-menu-item" onClick={() => openCoverModal(book)}>
                              Sửa ảnh bìa
                            </button>
                            <button
                              type="button"
                              className="lib-card-menu-item is-danger"
                              onClick={() => { setOpenMenuId(null); setDeletingBook(book); }}
                            >
                              Xóa sách
                            </button>
                          </div>
                        )}
                      </article>
                    );
                  })}
                </section>
              ) : (
                <section aria-label="Danh sách sách dạng bảng" className="lib-list-view">
                  {filteredBooks.map(book => {
                    const effectiveStatus = book.status === "ready" ? "ready" : (book.extraction_status || book.status);
                    const tone = statusTone(effectiveStatus);
                    const cover = coverTone(book.source_language);
                    return (
                      <Link key={book.id} href={`/books/${book.id}`} className="lib-list-row">
                        <div className="lib-list-main">
                          <div className={`lib-cover-xs lib-cover-${cover}${book.cover_url ? " lib-cover-has-img" : ""}`} aria-hidden="true">
                            {book.cover_url ? (
                              <img src={book.cover_url} alt="" className="lib-cover-img" />
                            ) : (
                              <span>{(book.source_language || "TXT").toUpperCase()}</span>
                            )}
                          </div>
                          <div className="lib-list-text">
                            <h3>{book.title || book.filename}</h3>
                            <p className="small muted">
                              {sourceName(book.source_language)} · {(book.source_format || "TXT").toUpperCase()}
                              {book.chapter_count > 0 ? ` · ${book.chapter_count} chương` : ""}
                            </p>
                          </div>
                        </div>
                        <div className="lib-list-right">
                          <span className={`lib-status-pill is-${tone}`}>{progressName(effectiveStatus)}</span>
                          <span className="button secondary compact">Mở</span>
                        </div>
                      </Link>
                    );
                  })}
                </section>
              )}

              {(offset > 0 || books.length >= 20) && (
                <div className="actions">
                  <button className="button quiet" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 20))}>
                    Trang trước
                  </button>
                  <span className="small muted">Trang {Math.floor(offset / 20) + 1}</span>
                  <button className="button quiet" disabled={books.length < 20} onClick={() => setOffset(offset + 20)}>
                    Trang sau
                  </button>
                </div>
              )}
            </>
          )}

          {jobs.length > 0 && (
            <section className="lib-block" aria-label="Tiến trình tải lên gần đây">
              <h2 className="lib-block-title">Đang xử lý gần đây</h2>
              <div className="panel">
                {jobs.map(job => (
                  <div className="record" key={job.id}>
                    <Link href={`/books/${job.book_id}`} className="record-title">
                      Sách {job.book_id.slice(0, 8)}
                    </Link>
                    <p className="small muted" style={{ marginBottom: 4 }}>
                      {job.status === "running" ? ingestionStageName(job.stage) : progressName(job.status)} ·{" "}
                      {job.stage === "parse"
                        ? (job.expected_sections > 0
                            ? `${job.processed_sections}/${job.expected_sections} trang hoặc phần`
                            : "Đang phân tích tài liệu")
                        : `${job.indexed_chunks}/${job.expected_chunks} đoạn đã lập chỉ mục`}
                    </p>
                    {job.warnings.length > 0 && (
                      <p className="status">{job.warnings.slice(0, 3).map(warningName).join(" · ")}</p>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}
        </div>
      </main>

      {/* Edit Book Info Modal */}
      {editingBook && (
        <div className="lib-modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="edit-book-title">
          <div className="lib-modal">
            <div className="lib-modal-head">
              <h2 id="edit-book-title">Sửa thông tin sách</h2>
              <button type="button" className="lib-icon-btn" aria-label="Đóng" onClick={() => setEditingBook(null)}>
                ✕
              </button>
            </div>
            <form onSubmit={saveBookDetails}>
              <div className="field">
                <label htmlFor="edit-title-input">Tên sách</label>
                <input
                  id="edit-title-input"
                  type="text"
                  required
                  maxLength={255}
                  value={editTitle}
                  onChange={e => setEditTitle(e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="edit-author-input">Tác giả</label>
                <input
                  id="edit-author-input"
                  type="text"
                  maxLength={255}
                  placeholder="Ví dụ: Maurice Maeterlinck"
                  value={editAuthor}
                  onChange={e => setEditAuthor(e.target.value)}
                />
              </div>
              <div className="lib-modal-meta">
                <span>Tệp gốc: {editingBook.filename}</span>
                <span>
                  {sourceName(editingBook.source_language)} · {(editingBook.source_format || "TXT").toUpperCase()} · {editingBook.chapter_count} chương
                </span>
              </div>
              <div className="lib-modal-actions">
                <button type="button" className="button quiet" disabled={modalBusy} onClick={() => setEditingBook(null)}>
                  Hủy
                </button>
                <button type="submit" className="button" disabled={modalBusy || !editTitle.trim()}>
                  {modalBusy ? "Đang lưu…" : "Lưu thay đổi"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Edit Book Cover Modal */}
      {coverModalBook && (
        <div className="lib-modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="edit-cover-title">
          <div className="lib-modal">
            <div className="lib-modal-head">
              <h2 id="edit-cover-title">Sửa ảnh bìa sách</h2>
              <button type="button" className="lib-icon-btn" aria-label="Đóng" onClick={closeCoverModal}>
                ✕
              </button>
            </div>
            <form onSubmit={saveBookCover}>
              <div style={{ display: "flex", gap: 16, alignItems: "center", marginBottom: 16 }}>
                <div
                  className={`lib-cover-md lib-cover-${coverTone(coverModalBook.source_language)}${(coverPreviewUrl || coverModalBook.cover_url) ? " lib-cover-has-img" : ""}`}
                  aria-hidden="true"
                >
                  {(coverPreviewUrl || coverModalBook.cover_url) ? (
                    <img src={coverPreviewUrl || coverModalBook.cover_url || ""} alt="" className="lib-cover-img" />
                  ) : (
                    <>
                      <span>{(coverModalBook.source_language || "TXT").toUpperCase()}</span>
                      <div>
                        <strong>{coverModalBook.title || coverModalBook.filename}</strong>
                        <small>{(coverModalBook.source_format || "TXT").toUpperCase()}</small>
                      </div>
                    </>
                  )}
                </div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <label htmlFor="book-cover-input" style={{ display: "block", marginBottom: 8, fontWeight: 500 }}>
                    Chọn ảnh bìa mới (PNG, JPG, WebP)
                  </label>
                  <input
                    id="book-cover-input"
                    type="file"
                    accept="image/png,image/jpeg,image/webp"
                    onChange={e => onSelectCoverFile(e.target.files?.[0] || null)}
                  />
                  <p className="small muted" style={{ marginTop: 8, marginBottom: 0 }}>
                    Tối đa 5 MB. Ảnh được lưu riêng tư trong tài khoản của bạn.
                  </p>
                </div>
              </div>
              <div className="lib-modal-actions">
                {coverModalBook.cover_url && (
                  <button
                    type="button"
                    className="button quiet"
                    disabled={modalBusy}
                    onClick={() => void removeBookCover()}
                    style={{ marginRight: "auto" }}
                  >
                    Xóa ảnh bìa
                  </button>
                )}
                <button type="button" className="button quiet" disabled={modalBusy} onClick={closeCoverModal}>
                  Hủy
                </button>
                <button type="submit" className="button" disabled={modalBusy || !coverFile}>
                  {modalBusy ? "Đang lưu…" : "Lưu ảnh bìa"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Delete Book Confirmation Modal */}
      {deletingBook && (
        <div className="lib-modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="delete-book-title">
          <div className="lib-modal">
            <div className="lib-modal-head">
              <h2 id="delete-book-title">Xóa sách khỏi thư viện?</h2>
              <button type="button" className="lib-icon-btn" aria-label="Đóng" onClick={() => setDeletingBook(null)}>
                ✕
              </button>
            </div>
            <p className="muted" style={{ marginBottom: 18 }}>
              Cuốn <strong>{deletingBook.title || deletingBook.filename}</strong> cùng toàn bộ bản dịch, dữ liệu chỉ mục và lịch sử hỏi đáp liên quan sẽ bị xóa vĩnh viễn.
            </p>
            <div className="lib-modal-actions">
              <button type="button" className="button quiet" disabled={modalBusy} onClick={() => setDeletingBook(null)}>
                Hủy
              </button>
              <button type="button" className="button danger" disabled={modalBusy} onClick={() => void confirmDeleteBook()}>
                {modalBusy ? "Đang xóa…" : "Xóa sách"}
              </button>
            </div>
          </div>
        </div>
      )}

      <LibraryGuideTour open={tourOpen} onClose={closeTour} onFinish={finishTour} />
    </div>
  );
}
