"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import WorkspaceSidebar from "@/components/WorkspaceSidebar";
import { api, ApiError } from "@/lib/api";
import type { Book, Profile, UserPreferences } from "@/lib/types";

export default function SettingsWorkspace() {
  const router = useRouter();
  const [profile, setProfile] = useState<Profile | null>(null);
  const [books, setBooks] = useState<Book[]>([]);
  const [conversations, setConversations] = useState<{ id: string; title: string }[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [savedToast, setSavedToast] = useState(false);
  const [error, setError] = useState("");

  const [displayName, setDisplayName] = useState("");
  const [readerTheme, setReaderTheme] = useState<"light" | "sepia" | "dark">("light");
  const [readerFontSize, setReaderFontSize] = useState<"sm" | "md" | "lg">("md");
  const [readerLayout, setReaderLayout] = useState<"parallel" | "vietnamese" | "original">("parallel");
  const [targetLanguage, setTargetLanguage] = useState<"Vietnamese" | "English">("Vietnamese");
  const [translationTone, setTranslationTone] = useState<"natural" | "academic" | "literal">("natural");
  const [consistentGlossary, setConsistentGlossary] = useState(true);
  const [alwaysCiteSources, setAlwaysCiteSources] = useState(true);

  const [exportBusy, setExportBusy] = useState(false);
  const [showDeleteModal, setShowDeleteModal] = useState(false);
  const [deletePassword, setDeletePassword] = useState("");
  const [deleteBusy, setDeleteBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [me, rows] = await Promise.all([
        api<Profile>("/auth/me"),
        api<Book[]>("/storage/books?offset=0&limit=5"),
      ]);
      setProfile(me);
      setBooks(rows);
      setDisplayName(me.display_name || "");
      const prefs = me.preferences || {};
      if (prefs.reader_theme) setReaderTheme(prefs.reader_theme);
      if (prefs.reader_font_size) setReaderFontSize(prefs.reader_font_size);
      if (prefs.reader_layout) setReaderLayout(prefs.reader_layout);
      if (prefs.target_language) setTargetLanguage(prefs.target_language);
      if (prefs.translation_tone) setTranslationTone(prefs.translation_tone);
      if (typeof prefs.consistent_glossary === "boolean") setConsistentGlossary(prefs.consistent_glossary);
      if (typeof prefs.always_cite_sources === "boolean") setAlwaysCiteSources(prefs.always_cite_sources);

      if (rows[0]?.id) {
        api<{ id: string; title: string }[]>(`/chat/conversations?book_id=${rows[0].id}`)
          .then(list => setConversations(list.slice(0, 3)))
          .catch(() => setConversations([]));
      }
      setError("");
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 401) {
        router.replace("/login");
        return;
      }
      setError(reason instanceof Error ? reason.message : "Không thể tải cài đặt.");
    } finally {
      setLoading(false);
    }
  }, [router]);

  useEffect(() => { void load(); }, [load]);

  async function saveSettings(event?: FormEvent) {
    event?.preventDefault();
    setBusy(true);
    setError("");
    try {
      const preferences: UserPreferences = {
        reader_theme: readerTheme,
        reader_font_size: readerFontSize,
        reader_layout: readerLayout,
        target_language: targetLanguage,
        translation_tone: translationTone,
        consistent_glossary: consistentGlossary,
        always_cite_sources: alwaysCiteSources,
      };
      const updated = await api<Profile>("/auth/me", {
        method: "PATCH",
        body: JSON.stringify({ display_name: displayName.trim(), preferences }),
      });
      setProfile(updated);
      setSavedToast(true);
      setTimeout(() => setSavedToast(false), 2600);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Không thể lưu thay đổi.");
    } finally {
      setBusy(false);
    }
  }

  async function exportPersonalData() {
    setExportBusy(true);
    setError("");
    try {
      const payload = await api<Record<string, unknown>>("/auth/export");
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `folioryn-export-${new Date().toISOString().slice(0, 10)}.json`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Không thể xuất dữ liệu cá nhân.");
    } finally {
      setExportBusy(false);
    }
  }

  async function confirmDeleteAccount(event: FormEvent) {
    event.preventDefault();
    setDeleteBusy(true);
    setError("");
    try {
      await api<void>("/auth/me", {
        method: "DELETE",
        body: JSON.stringify({ password: deletePassword }),
      });
      router.replace("/");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Không thể xóa tài khoản.");
    } finally {
      setDeleteBusy(false);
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

  const activeBook = books[0] || null;
  const shownName = profile?.display_name || profile?.email?.split("@")[0] || "Độc giả";
  const initials = (profile?.display_name || profile?.email || "FL").slice(0, 2).toUpperCase();

  return (
    <div className="lib-layout">
      <WorkspaceSidebar
        activeSection="settings"
        profile={profile}
        books={books}
        conversations={conversations}
        onNewChat={() => router.push(activeBook ? `/books/${activeBook.id}?tab=chat` : "/library#upload")}
        onUpload={() => router.push("/library#upload")}
        onSearchWorkspace={() => router.push("/library")}
        onLogout={() => void logout()}
      />

      <main className="lib-main">
        <header className="lib-topbar">
          <div className="lib-topbar-title">
            <h1>Cài đặt</h1>
            <span className="lib-topbar-count">Tùy chỉnh hồ sơ, trình đọc song ngữ và trợ lý dịch thuật</span>
          </div>
          <div className="actions">
            {savedToast && (
              <span className="set-save-toast" role="status">
                Đã lưu thay đổi
              </span>
            )}
            <button type="button" onClick={() => void saveSettings()} disabled={busy || loading} className="button">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true">
                <polyline points="20 6 9 17 4 12" />
              </svg>
              <span>{busy ? "Đang lưu…" : "Lưu thay đổi"}</span>
            </button>
          </div>
        </header>

        <div className="set-content">
          {error && <p role="alert" className="status error">{error}</p>}

          {loading ? (
            <p role="status" className="muted">Đang tải cài đặt…</p>
          ) : (
            <form onSubmit={saveSettings} className="set-stack">
              {/* Identity Block */}
              <section className="set-card set-identity">
                <div className="set-identity-left">
                  <div className="set-avatar" aria-hidden="true">{initials}</div>
                  <div>
                    <div className="set-identity-name-row">
                      <h2>{shownName}</h2>
                      <span className="set-active-pill">
                        <span className="set-active-dot" aria-hidden="true" />
                        <span>Đang hoạt động</span>
                      </span>
                    </div>
                    <p className="small muted" style={{ margin: 0 }}>
                      {profile?.email} · {profile?.library_count ?? 0} cuốn sách trong thư viện
                    </p>
                  </div>
                </div>
                <a href="#display-name" className="button secondary compact">
                  Chỉnh sửa hồ sơ
                </a>
              </section>

              {/* Section 1: Tài khoản & Ngôn ngữ */}
              <section className="set-card">
                <div className="set-card-head">
                  <div>
                    <h2>Tài khoản &amp; Ngôn ngữ</h2>
                    <p className="small muted">Thông tin cá nhân và ngôn ngữ đích mặc định khi tải sách mới.</p>
                  </div>
                </div>

                <div className="set-grid-2">
                  <div className="field">
                    <label htmlFor="display-name">Tên hiển thị</label>
                    <input
                      id="display-name"
                      type="text"
                      maxLength={120}
                      placeholder="Nhập tên hiển thị"
                      value={displayName}
                      onChange={e => setDisplayName(e.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="account-email">Email</label>
                    <input
                      id="account-email"
                      type="email"
                      value={profile?.email || ""}
                      disabled
                      title="Email dùng để đăng nhập"
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="target-lang">Ngôn ngữ dịch mặc định</label>
                    <select
                      id="target-lang"
                      value={targetLanguage}
                      onChange={e => setTargetLanguage(e.target.value as "Vietnamese" | "English")}
                    >
                      <option value="Vietnamese">Tiếng Việt (chuẩn văn học)</option>
                      <option value="English">English</option>
                    </select>
                  </div>
                </div>
              </section>

              {/* Section 2: Trình đọc song ngữ */}
              <section className="set-card">
                <div className="set-card-head">
                  <div>
                    <h2>Trình đọc song ngữ</h2>
                    <p className="small muted">Tùy chỉnh nền giấy, cỡ chữ và chế độ hiển thị mặc định khi mở sách.</p>
                  </div>
                  <span className="lib-lang-pill">Noto Serif</span>
                </div>

                <div className="set-field-block">
                  <span className="set-label">Nền đọc mặc định</span>
                  <div className="set-swatch-grid">
                    {(
                      [
                        { id: "light", label: "Giấy vellum", cls: "is-light" },
                        { id: "sepia", label: "Sepia cổ điển", cls: "is-sepia" },
                        { id: "dark", label: "Tối ấm", cls: "is-dark" },
                      ] as const
                    ).map(item => (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => setReaderTheme(item.id)}
                        className={`set-swatch ${item.cls}${readerTheme === item.id ? " is-selected" : ""}`}
                      >
                        <span className="set-swatch-left">
                          <span className={`set-swatch-box ${item.cls}`} aria-hidden="true" />
                          <span>{item.label}</span>
                        </span>
                        {readerTheme === item.id && <span aria-hidden="true">✓</span>}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="set-grid-2">
                  <div className="field">
                    <label htmlFor="reader-size">Cỡ chữ đọc</label>
                    <select
                      id="reader-size"
                      value={readerFontSize}
                      onChange={e => setReaderFontSize(e.target.value as "sm" | "md" | "lg")}
                    >
                      <option value="sm">Nhỏ (16px)</option>
                      <option value="md">Vừa chuẩn (18px)</option>
                      <option value="lg">Lớn thoải mái (20px)</option>
                    </select>
                  </div>
                  <div className="field">
                    <label htmlFor="reader-layout">Chế độ hiển thị mặc định</label>
                    <select
                      id="reader-layout"
                      value={readerLayout}
                      onChange={e => setReaderLayout(e.target.value as "parallel" | "vietnamese" | "original")}
                    >
                      <option value="parallel">Song ngữ hai cột</option>
                      <option value="vietnamese">Chỉ bản dịch Tiếng Việt</option>
                      <option value="original">Chỉ nguyên bản</option>
                    </select>
                  </div>
                </div>
              </section>

              {/* Section 3: Dịch thuật & Trợ lý AI */}
              <section className="set-card">
                <div className="set-card-head">
                  <div>
                    <h2>Dịch thuật &amp; Trợ lý AI</h2>
                    <p className="small muted">Kiểm soát giọng văn dịch và cách trích dẫn nguồn trong hội thoại.</p>
                  </div>
                  <span className="lib-status-pill is-success">Book Memory đã bật</span>
                </div>

                <div className="set-field-block">
                  <span className="set-label">Văn phong dịch thuật mặc định</span>
                  <div className="set-swatch-grid">
                    {(
                      [
                        { id: "natural", title: "Văn học tự nhiên", sub: "Mượt mà, giữ nhịp điệu tiểu thuyết" },
                        { id: "academic", title: "Học thuật chính xác", sub: "Giữ chuẩn thuật ngữ nghiên cứu" },
                        { id: "literal", title: "Sát nguyên bản", sub: "Ưu tiên đối chiếu cấu trúc câu" },
                      ] as const
                    ).map(item => (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => setTranslationTone(item.id)}
                        className={`set-tone-card${translationTone === item.id ? " is-selected" : ""}`}
                      >
                        <strong>{item.title}</strong>
                        <span>{item.sub}</span>
                      </button>
                    ))}
                  </div>
                </div>

                <div className="set-toggle-list">
                  <div className="set-toggle-row">
                    <div>
                      <strong>Giữ nhất quán thuật ngữ qua các chương</strong>
                      <p className="small muted">Tự động áp dụng tên riêng, đại từ và thuật ngữ đã duyệt từ Book Memory.</p>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={consistentGlossary}
                      onClick={() => setConsistentGlossary(v => !v)}
                      className={`set-switch${consistentGlossary ? " is-on" : ""}`}
                    >
                      <span />
                    </button>
                  </div>

                  <div className="set-toggle-row">
                    <div>
                      <strong>Luôn kèm trích dẫn trang gốc trong chat AI</strong>
                      <p className="small muted">Mỗi câu trả lời đều gắn thẻ chương và đoạn trích để kiểm chứng trực tiếp.</p>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={alwaysCiteSources}
                      onClick={() => setAlwaysCiteSources(v => !v)}
                      className={`set-switch${alwaysCiteSources ? " is-on" : ""}`}
                    >
                      <span />
                    </button>
                  </div>
                </div>
              </section>

              {/* Section 4: Dữ liệu & Bảo mật */}
              <section className="set-card">
                <div className="set-card-head">
                  <div>
                    <h2>Dữ liệu &amp; Bảo mật</h2>
                    <p className="small muted">Quản lý bản sao lưu ghi chú và tài khoản cá nhân.</p>
                  </div>
                </div>

                <div className="set-action-row">
                  <div>
                    <strong>Sao lưu ghi chú &amp; bảng thuật ngữ</strong>
                    <p className="small muted">Tải xuống toàn bộ đoạn tô sáng, câu hỏi AI và từ điển riêng của bạn (JSON).</p>
                  </div>
                  <button type="button" disabled={exportBusy} onClick={() => void exportPersonalData()} className="button secondary compact">
                    {exportBusy ? "Đang xuất…" : "Xuất dữ liệu cá nhân"}
                  </button>
                </div>

                <div className="set-action-row is-danger">
                  <div>
                    <strong style={{ color: "var(--error)" }}>Xóa tài khoản vĩnh viễn</strong>
                    <p className="small muted">Xóa toàn bộ sách đã tải lên, bản dịch và lịch sử trò chuyện. Thao tác không thể hoàn tác.</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => { setDeletePassword(""); setShowDeleteModal(true); }}
                    className="button danger compact"
                  >
                    Xóa tài khoản
                  </button>
                </div>
              </section>
            </form>
          )}
        </div>
      </main>

      {showDeleteModal && (
        <div className="lib-modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="delete-account-title">
          <div className="lib-modal">
            <div className="lib-modal-head">
              <h2 id="delete-account-title">Xác nhận xóa tài khoản?</h2>
              <button type="button" className="lib-icon-btn" aria-label="Đóng" onClick={() => setShowDeleteModal(false)}>
                ✕
              </button>
            </div>
            <p className="muted" style={{ marginBottom: 14 }}>
              Toàn bộ sách, bản dịch, ghi chú và lịch sử hội thoại sẽ bị xóa vĩnh viễn. Nhập mật khẩu của bạn để xác nhận:
            </p>
            <form onSubmit={confirmDeleteAccount}>
              <div className="field">
                <label htmlFor="delete-account-pw">Mật khẩu hiện tại</label>
                <input
                  id="delete-account-pw"
                  type="password"
                  required
                  autoComplete="current-password"
                  value={deletePassword}
                  onChange={e => setDeletePassword(e.target.value)}
                />
              </div>
              <div className="lib-modal-actions">
                <button type="button" className="button quiet" disabled={deleteBusy} onClick={() => setShowDeleteModal(false)}>
                  Hủy
                </button>
                <button type="submit" className="button danger" disabled={deleteBusy || !deletePassword}>
                  {deleteBusy ? "Đang xóa…" : "Xóa vĩnh viễn"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
