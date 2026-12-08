"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { Book, IngestionJob, Profile } from "@/lib/types";

const formats = ".txt,.epub,.pdf,.docx";
const ingestionStageName = (stage: string) => ({upload: "Đang tải lên", parse: "Đang trích xuất và nhận dạng chữ", index: "Đang chuẩn bị tìm kiếm", verify: "Đang kiểm tra nội dung", complete: "Đã xử lý xong"}[stage] || "Đang xử lý");
const sourceName = (code: string | null) => ({en: "English", vi: "Tiếng Việt", mul: "Nhiều ngôn ngữ", und: "Chưa xác định"}[code || "und"] || code || "Chưa xác định");
const progressName = (status: string) => ({ready: "Sẵn sàng đọc", complete: "Trích xuất xong", processing: "Đang xử lý", queued: "Đang chờ", receiving: "Đang tải lên", running: "Đang xử lý", needs_review: "Cần kiểm tra nội dung", ocr_required: "Cần nhận dạng chữ", incomplete: "Nội dung chưa đầy đủ", failed: "Xử lý thất bại", canceled: "Đã hủy"}[status] || "Cần kiểm tra trạng thái");
const warningName = (code: string) => ({source_language_insufficient_text: "Chưa đủ chữ để xác định ngôn ngữ nguồn.", source_language_low_confidence: "Chưa thể xác định chắc chắn ngôn ngữ nguồn.", source_language_mixed: "Sách có thể chứa nhiều ngôn ngữ.", source_language_metadata_conflict: "Ngôn ngữ ghi trong file khác với nội dung được trích xuất."}[code] || "Có cảnh báo trích xuất; hãy kiểm tra bản gốc.");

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

  const refresh = useCallback(async () => {
    try {
      const [me, rows] = await Promise.all([api<Profile>("/auth/me"), api<Book[]>(`/storage/books?offset=${offset}&limit=20`)]);
      setProfile(me); setBooks(rows); setError("");
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 401) { router.replace("/login"); return; }
      setError(reason instanceof Error ? reason.message : "Could not load your library.");
    } finally { setLoading(false); }
  }, [offset, router]);

  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    if (!jobs.some(job => !["ready", "failed", "needs_review", "ocr_required", "incomplete", "canceled"].includes(job.status))) return;
    const timer = setInterval(async () => {
      const updated = await Promise.all(jobs.map(job => api<IngestionJob>(`/ingestion/jobs/${job.id}`).catch(() => job)));
      setJobs(updated);
      if (updated.some(job => job.status === "ready")) void refresh();
    }, 4000);
    return () => clearInterval(timer);
  }, [jobs, refresh]);

  async function upload(event: FormEvent) {
    event.preventDefault(); if (!file) return;
    setBusy(true); setError("");
    try {
      const body = new FormData(); body.set("file", file);
      const job = await api<IngestionJob>("/ingestion/upload", { method: "POST", body });
      setJobs(current => [job, ...current]); setFile(null);
      const input = document.getElementById("book-file") as HTMLInputElement | null;
      if (input) input.value = "";
      await refresh();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Upload failed."); }
    finally { setBusy(false); }
  }

  async function logout() {
    try { await api<void>("/auth/logout", { method: "POST" }); router.replace("/"); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Sign out failed."); }
  }

  return <div className="shell">
    <header className="topbar"><Link className="brand" href="/library">Folioryn</Link><nav className="topnav" aria-label="Workspace"><span className="small muted">{profile?.email}</span><button className="button quiet" onClick={logout}>Sign out</button></nav></header>
    <main>
      <div className="page-head"><div><p className="eyebrow">Private workspace</p><h1>Your library</h1><p className="muted">Only the books you bring here appear on this shelf.</p></div></div>
      {error && <p role="alert" className="status error">{error}</p>}
      {loading ? <p role="status">Opening your library…</p> : books.length === 0 && offset === 0 ?
        <section className="empty-library"><div className="empty-copy"><p className="eyebrow">A beginning of your own</p><h2>Your shelf is waiting.</h2><p className="lead">Upload a book you own to create your first private reading and translation workspace.</p><a className="button" href="#upload">Add your first book</a></div><div className="empty-visual" aria-hidden="true"><span>Every story begins somewhere.</span></div></section> :
        <section aria-label="Books" className="library-list">{books.map(book => <Link key={book.id} className="library-row" href={`/books/${book.id}`}><span><span className="book-title">{book.title || book.filename}</span><span className="small muted">{sourceName(book.source_language)} · {book.source_format || "TXT"}</span></span><span className="badge">{progressName(book.status === "ready" ? "ready" : (book.extraction_status || book.status))}</span></Link>)}
          <div className="actions" style={{marginTop: 24}}><button className="button quiet" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 20))}>Previous</button><span className="small muted">Page {Math.floor(offset / 20) + 1}</span><button className="button quiet" disabled={books.length < 20} onClick={() => setOffset(offset + 20)}>Next</button></div>
        </section>}
      <section id="upload" className="section" style={{paddingTop: 55}}><div className="section-head"><div><p className="eyebrow">Add to your shelf</p><h2>Upload a book</h2></div></div><form className="upload-area" onSubmit={upload}><label htmlFor="book-file">Choose your TXT, EPUB, PDF, or DOCX file</label><div className="actions" style={{marginTop: 15}}><input id="book-file" type="file" accept={formats} required onChange={event => setFile(event.target.files?.[0] || null)} /><button className="button" type="submit" disabled={!file || busy}>{busy ? "Uploading…" : "Upload privately"}</button></div><p className="small muted" style={{marginTop: 15}}>Maximum 25 MB. Scanned pages are recognized locally when possible and may need review. Processing continues in the ingestion worker.</p></form></section>
      {jobs.length > 0 && <section className="section" aria-label="Recent uploads"><h2>Recent processing</h2>{jobs.map(job => <div className="record" key={job.id}><Link href={`/books/${job.book_id}`} className="record-title">Book {job.book_id.slice(0, 8)}</Link><p className="small muted">{job.status === "running" ? ingestionStageName(job.stage) : progressName(job.status)} · {job.stage === "parse" ? (job.expected_sections > 0 ? `${job.processed_sections}/${job.expected_sections} trang hoặc phần` : "Đang phân tích tài liệu") : `${job.indexed_chunks}/${job.expected_chunks} indexed`}</p>{job.warnings.length > 0 && <p className="status">{job.warnings.slice(0, 3).map(warningName).join(" · ")}</p>}</div>)}</section>}
    </main><footer className="footer">Your books remain in your private workspace.</footer>
  </div>;
}
