"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import BrandMark from "@/components/BrandMark";
import { api } from "@/lib/api";
import type { Book, Profile, SearchHit } from "@/lib/types";

export type BookTab = "read" | "translation" | "memory" | "search" | "chat";
export type SidebarSection = "library" | "settings" | BookTab;

type ConversationItem = { id: string; title: string };

type WorkspaceSidebarProps = {
  activeSection: SidebarSection;
  profile: Profile | null;
  books: Book[];
  activeBookId?: string;
  conversations: ConversationItem[];
  activeConversationId?: string;
  onNewChat: () => void;
  onUpload: () => void;
  onSearchWorkspace?: () => void;
  onSelectTab?: (tab: BookTab) => void;
  onSelectConversation?: (conversationId: string) => void;
  onRenameConversation?: (conversationId: string, title: string) => void;
  onDeleteConversation?: (conversationId: string) => void;
  onLogout: () => void;
  translationProgress?: number | null;
  translationStatus?: string | null;
};

function userInitials(profile: Profile | null): string {
  const name = profile?.display_name?.trim();
  if (name) {
    const parts = name.split(/\s+/).filter(Boolean);
    if (parts.length >= 2) {
      return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
    }
    return name.slice(0, 2).toUpperCase();
  }
  const email = profile?.email;
  if (!email) return "FL";
  return email.slice(0, 2).toUpperCase();
}

export default function WorkspaceSidebar({
  activeSection,
  profile,
  books,
  activeBookId,
  conversations,
  activeConversationId,
  onNewChat,
  onUpload,
  onSearchWorkspace,
  onSelectTab,
  onSelectConversation,
  onRenameConversation,
  onDeleteConversation,
  onLogout,
  translationProgress,
  translationStatus,
}: WorkspaceSidebarProps) {
  const router = useRouter();
  const [collapsed, setCollapsed] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [convList, setConvList] = useState<ConversationItem[]>(conversations);
  const [convMenuId, setConvMenuId] = useState<string | null>(null);
  const [editingConvId, setEditingConvId] = useState<string | null>(null);
  const [editingConvTitle, setEditingConvTitle] = useState("");
  const [convBusy, setConvBusy] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [paletteQuery, setPaletteQuery] = useState("");
  const [passageHits, setPassageHits] = useState<SearchHit[]>([]);
  const [searchingPassages, setSearchingPassages] = useState(false);
  const [activeCmdIdx, setActiveCmdIdx] = useState(0);
  const footRef = useRef<HTMLDivElement | null>(null);
  const paletteInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    setConvList(conversations);
  }, [conversations]);

  useEffect(() => {
    if (!convMenuId) return;
    function onDocClick() {
      setConvMenuId(null);
    }
    window.addEventListener("click", onDocClick);
    return () => window.removeEventListener("click", onDocClick);
  }, [convMenuId]);

  async function saveConversationTitle(id: string) {
    const clean = editingConvTitle.trim();
    if (!clean || convBusy) return;
    setConvBusy(true);
    try {
      const updated = await api<ConversationItem>(`/chat/conversations/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ title: clean }),
      });
      setConvList(cur => cur.map(c => (c.id === id ? { ...c, title: updated.title } : c)));
      onRenameConversation?.(id, updated.title);
      setEditingConvId(null);
    } catch {
      // Keep editor open if request fails.
    } finally {
      setConvBusy(false);
    }
  }

  async function removeConversation(id: string) {
    if (convBusy) return;
    setConvBusy(true);
    try {
      await api<void>(`/chat/conversations/${id}`, { method: "DELETE" });
      setConvList(cur => cur.filter(c => c.id !== id));
      onDeleteConversation?.(id);
      setConvMenuId(null);
    } catch {
      // Keep item if delete fails.
    } finally {
      setConvBusy(false);
    }
  }

  useEffect(() => {
    function onGlobalKeyDown(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen((prev) => !prev);
      } else if (event.key === "Escape" && paletteOpen) {
        setPaletteOpen(false);
      }
    }
    window.addEventListener("keydown", onGlobalKeyDown);
    return () => window.removeEventListener("keydown", onGlobalKeyDown);
  }, [paletteOpen]);

  useEffect(() => {
    if (!paletteOpen) return;
    setActiveCmdIdx(0);
    const id = requestAnimationFrame(() => paletteInputRef.current?.focus());
    return () => cancelAnimationFrame(id);
  }, [paletteOpen]);

  useEffect(() => {
    if (!paletteOpen) return;
    const clean = paletteQuery.trim();
    if (clean.length < 2) {
      setPassageHits([]);
      setSearchingPassages(false);
      return;
    }
    let active = true;
    setSearchingPassages(true);
    const timer = setTimeout(() => {
      const qs = activeBookId
        ? `/books/search?q=${encodeURIComponent(clean)}&book_id=${activeBookId}&limit=4`
        : `/books/search?q=${encodeURIComponent(clean)}&limit=4`;
      api<{ results: SearchHit[] }>(qs)
        .then((res) => {
          if (active) setPassageHits(res.results || []);
        })
        .catch(() => {
          if (active) setPassageHits([]);
        })
        .finally(() => {
          if (active) setSearchingPassages(false);
        });
    }, 280);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [paletteOpen, paletteQuery, activeBookId]);

  const commandItems = useMemo(() => {
    const q = paletteQuery.trim().toLowerCase();
    type CmdItem = {
      id: string;
      group: string;
      title: string;
      subtitle?: string;
      run: () => void;
    };
    const items: CmdItem[] = [];

    const navActions: CmdItem[] = [
      { id: "nav-lib", group: "Điều hướng nhanh", title: "Thư viện của tôi (My Library)", run: () => router.push("/library") },
      { id: "nav-newchat", group: "Điều hướng nhanh", title: "Hội thoại mới (New chat)", run: () => onNewChat() },
      { id: "nav-upload", group: "Điều hướng nhanh", title: "Tải sách lên", run: () => onUpload() },
      { id: "nav-settings", group: "Điều hướng nhanh", title: "Cài đặt tài khoản", run: () => router.push("/settings") },
    ];
    if (activeBookId && onSelectTab) {
      navActions.unshift(
        { id: "tab-read", group: "Sách hiện tại", title: "Mở Reader (Đọc song ngữ)", run: () => onSelectTab("read") },
        { id: "tab-tr", group: "Sách hiện tại", title: "Mở Translation (Dịch thuật)", run: () => onSelectTab("translation") },
        { id: "tab-mem", group: "Sách hiện tại", title: "Mở Book Memory (Bộ nhớ sách)", run: () => onSelectTab("memory") },
        { id: "tab-sr", group: "Sách hiện tại", title: "Tìm kiếm trong sách (Search inside book)", run: () => onSelectTab("search") },
        { id: "tab-ai", group: "Sách hiện tại", title: "Hỏi AI về sách (Ask AI)", run: () => onSelectTab("chat") },
      );
    }

    for (const actItem of navActions) {
      if (!q || actItem.title.toLowerCase().includes(q) || actItem.group.toLowerCase().includes(q)) {
        items.push(actItem);
      }
    }

    for (const book of books) {
      const label = book.title || book.filename;
      const author = book.author ? ` · ${book.author}` : "";
      if (!q || label.toLowerCase().includes(q) || (book.author || "").toLowerCase().includes(q)) {
        items.push({
          id: `book-${book.id}`,
          group: "Sách trong thư viện",
          title: label,
          subtitle: `${book.source_language || "Tự nhận diện"}${author}`,
          run: () => router.push(`/books/${book.id}`),
        });
      }
    }

    for (const conv of conversations) {
      if (!q || conv.title.toLowerCase().includes(q)) {
        items.push({
          id: `conv-${conv.id}`,
          group: "Hội thoại gần đây",
          title: conv.title,
          run: () => {
            if (onSelectConversation) onSelectConversation(conv.id);
            else if (activeBookId) router.push(`/books/${activeBookId}?tab=chat`);
          },
        });
      }
    }

    for (let i = 0; i < passageHits.length; i += 1) {
      const hit = passageHits[i];
      items.push({
        id: `hit-${hit.book_id}-${i}`,
        group: "Đoạn văn khớp ngữ nghĩa",
        title: hit.text.length > 110 ? `${hit.text.slice(0, 110)}…` : hit.text,
        subtitle: hit.filename,
        run: () => {
          if (hit.book_id === activeBookId && onSelectTab) {
            onSelectTab("search");
          } else {
            router.push(`/books/${hit.book_id}?tab=search`);
          }
        },
      });
    }

    return items.slice(0, 18);
  }, [paletteQuery, books, conversations, passageHits, activeBookId, onSelectTab, onSelectConversation, onNewChat, onUpload, router]);

  useEffect(() => {
    if (!menuOpen) return;
    function onPointerDown(event: MouseEvent) {
      if (footRef.current && !footRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setMenuOpen(false);
    }
    document.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);

  const currentBookId = activeBookId || books[0]?.id;
  const bookTabHref = (tab: BookTab) => (currentBookId ? `/books/${currentBookId}?tab=${tab}` : "/library#upload");

  function renderBookTabLink(tab: BookTab, label: string, icon: React.ReactNode) {
    const isActive = activeSection === tab;
    const className = `lib-subnav-item${isActive ? " is-active" : ""}`;
    const showTranslationBar =
      tab === "translation" &&
      ((translationProgress !== null && translationProgress !== undefined) ||
        translationStatus === "queued" ||
        translationStatus === "running" ||
        translationStatus === "completed" ||
        translationStatus === "paused");
    const pct = Math.min(100, Math.max(0, translationProgress ?? 0));

    const inner = (
      <>
        <span className="lib-subnav-row">
          <span className="lib-subnav-main">
            {icon}
            <span>{label}</span>
          </span>
          {showTranslationBar && (
            <span className="lib-nav-pct">
              {translationStatus === "queued" && pct === 0 ? "Chờ" : `${pct}%`}
            </span>
          )}
        </span>
        {showTranslationBar && (
          <span className="lib-nav-progress-track" aria-hidden="true">
            <span
              className={`lib-nav-progress-fill${pct >= 100 || translationStatus === "completed" ? " is-done" : ""}`}
              style={{ width: `${pct}%` }}
            />
          </span>
        )}
      </>
    );

    if (onSelectTab && currentBookId) {
      return (
        <button
          type="button"
          onClick={() => onSelectTab(tab)}
          aria-current={isActive ? "page" : undefined}
          className={`${className}${showTranslationBar ? " has-progress" : ""}`}
        >
          {inner}
        </button>
      );
    }
    return (
      <Link
        href={bookTabHref(tab)}
        aria-current={isActive ? "page" : undefined}
        className={`${className}${showTranslationBar ? " has-progress" : ""}`}
      >
        {inner}
      </Link>
    );
  }

  return (
    <aside id="app-sidebar" data-tour="sidebar" className={`lib-sidebar${collapsed ? " is-collapsed" : ""}`}>
      <div className="lib-sidebar-top">
        <div className="lib-sidebar-brand">
          <BrandMark href="/library" />
          <button
            type="button"
            onClick={() => setCollapsed(v => !v)}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            className="lib-icon-btn"
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <rect x="3" y="3" width="18" height="18" rx="2" />
              <line x1="9" y1="3" x2="9" y2="21" />
            </svg>
          </button>
        </div>

        <div className="lib-quick-actions">
          <div className="lib-quick-row lib-sidebar-label">
            <button type="button" onClick={onNewChat} className="lib-quick-card-btn">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M12 20h9" />
                <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z" />
              </svg>
              <span>New chat</span>
            </button>
            <button type="button" onClick={onUpload} className="lib-quick-primary-btn">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                <polyline points="14 2 14 8 20 8" />
                <line x1="12" y1="18" x2="12" y2="12" />
                <polyline points="9 15 12 12 15 15" />
              </svg>
              <span>Upload</span>
            </button>
          </div>
          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            className="lib-search-trigger"
            aria-label="Mở tìm kiếm nhanh (Ctrl+K)"
          >
            <span className="lib-search-trigger-left">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <circle cx="11" cy="11" r="8" />
                <line x1="21" y1="21" x2="16.65" y2="16.65" />
              </svg>
              <span className="lib-sidebar-label">Tìm kiếm nhanh</span>
            </span>
            <span className="lib-shortcut-key lib-sidebar-label">⌘K</span>
          </button>
        </div>

        <nav aria-label="Main navigation" className="lib-nav">
          <Link
            href="/library"
            aria-current={activeSection === "library" ? "page" : undefined}
            className={`lib-nav-item${activeSection === "library" ? " is-active" : ""}`}
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
              <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
            </svg>
            <span className="lib-sidebar-label">Thư viện của tôi</span>
          </Link>

          <div className="lib-sidebar-section lib-sidebar-label">
            <span className="lib-sidebar-heading">Mở gần đây</span>
            {books.length === 0 ? (
              <span className="lib-sidebar-empty">Chưa có sách nào</span>
            ) : (
              books.slice(0, 3).map(book => (
                <Link
                  key={book.id}
                  href={`/books/${book.id}`}
                  className={`lib-recent-link${activeBookId === book.id ? " is-current" : ""}`}
                >
                  <span className="lib-recent-title">{book.title || book.filename}</span>
                  <span className="lib-recent-fmt">
                    {book.chapter_count > 0 ? `${book.chapter_count} chương` : (book.source_format || "TXT").toUpperCase()}
                  </span>
                </Link>
              ))
            )}
          </div>

          <div className="lib-sidebar-section lib-sidebar-label">
            <span className="lib-sidebar-heading">Sách đang mở</span>
            {renderBookTabLink(
              "read",
              "Đọc sách",
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z" />
                <path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z" />
              </svg>,
            )}
            {renderBookTabLink(
              "translation",
              "Dịch thuật",
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="m5 8 6 6" />
                <path d="m4 14 6-6 2-3" />
                <path d="M2 5h12" />
                <path d="M7 2h1" />
                <path d="m22 22-5-10-5 10" />
                <path d="M14 18h6" />
              </svg>,
            )}
            {renderBookTabLink(
              "memory",
              "Bộ nhớ sách",
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M12 2a7 7 0 0 0-7 7c0 2.5 1.3 4.7 3.3 5.9L9 19h6l.7-4.1A7 7 0 0 0 12 2z" />
                <line x1="9" y1="22" x2="15" y2="22" />
              </svg>,
            )}
            {renderBookTabLink(
              "search",
              "Tìm trong sách",
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                <circle cx="11.5" cy="14.5" r="2.5" />
                <path d="M13.5 16.5 15 18" />
              </svg>,
            )}
            {renderBookTabLink(
              "chat",
              "Hỏi AI",
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
              </svg>,
            )}
          </div>

          <div className="lib-sidebar-section lib-sidebar-label">
            <span className="lib-sidebar-heading">Hội thoại gần đây</span>
            {convList.length === 0 ? (
              <span className="lib-sidebar-empty">Chưa có hội thoại</span>
            ) : (
              convList.map(item => (
                <div
                  key={item.id}
                  className={`lib-recent-row${activeConversationId === item.id ? " is-current" : ""}`}
                >
                  {editingConvId === item.id ? (
                    <form
                      className="lib-conv-edit-form"
                      onSubmit={event => {
                        event.preventDefault();
                        void saveConversationTitle(item.id);
                      }}
                    >
                      <input
                        type="text"
                        value={editingConvTitle}
                        onChange={e => setEditingConvTitle(e.target.value)}
                        onKeyDown={e => {
                          if (e.key === "Escape") setEditingConvId(null);
                        }}
                        aria-label="Tên hội thoại mới"
                        className="lib-conv-edit-input"
                        autoFocus
                        maxLength={255}
                      />
                      <button type="submit" className="lib-conv-edit-btn" disabled={convBusy || !editingConvTitle.trim()} title="Lưu">
                        ✓
                      </button>
                      <button type="button" className="lib-conv-edit-btn" onClick={() => setEditingConvId(null)} title="Hủy">
                        ✕
                      </button>
                    </form>
                  ) : (
                    <>
                      {onSelectConversation ? (
                        <button
                          type="button"
                          onClick={() => onSelectConversation(item.id)}
                          className={`lib-recent-link lib-recent-btn${activeConversationId === item.id ? " is-current" : ""}`}
                        >
                          <span className="lib-recent-title">{item.title}</span>
                        </button>
                      ) : (
                        <Link
                          href={bookTabHref("chat")}
                          className={`lib-recent-link${activeConversationId === item.id ? " is-current" : ""}`}
                        >
                          <span className="lib-recent-title">{item.title}</span>
                        </Link>
                      )}
                      <button
                        type="button"
                        aria-label={`Thao tác cho ${item.title}`}
                        aria-expanded={convMenuId === item.id}
                        className="lib-recent-more"
                        onClick={event => {
                          event.stopPropagation();
                          setConvMenuId(convMenuId === item.id ? null : item.id);
                        }}
                      >
                        ···
                      </button>
                      {convMenuId === item.id && (
                        <div className="lib-conv-menu" role="menu" onClick={e => e.stopPropagation()}>
                          <button
                            type="button"
                            role="menuitem"
                            className="lib-card-menu-item"
                            onClick={() => {
                              setConvMenuId(null);
                              setEditingConvId(item.id);
                              setEditingConvTitle(item.title);
                            }}
                          >
                            Sửa tên
                          </button>
                          <button
                            type="button"
                            role="menuitem"
                            className="lib-card-menu-item is-danger"
                            disabled={convBusy}
                            onClick={() => void removeConversation(item.id)}
                          >
                            Xóa
                          </button>
                        </div>
                      )}
                    </>
                  )}
                </div>
              ))
            )}
          </div>
        </nav>
      </div>

      <div ref={footRef} className="lib-sidebar-foot">
        {menuOpen && (
          <div className="lib-user-popover" role="menu" aria-label="Menu tài khoản">
            <div className="lib-user-popover-head">
              <span className="small muted">{profile?.email || "Tài khoản Folioryn"}</span>
            </div>
            <Link
              href="/settings"
              role="menuitem"
              onClick={() => setMenuOpen(false)}
              className={`lib-card-menu-item lib-popover-item${activeSection === "settings" ? " is-active" : ""}`}
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <circle cx="12" cy="12" r="3" />
                <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
              </svg>
              <span>Cài đặt</span>
            </Link>
            <div className="lib-card-menu-divider" role="separator" />
            <button
              type="button"
              role="menuitem"
              onClick={() => { setMenuOpen(false); onLogout(); }}
              className="lib-card-menu-item lib-popover-item is-danger"
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
                <polyline points="16 17 21 12 16 7" />
                <line x1="21" y1="12" x2="9" y2="12" />
              </svg>
              <span>Đăng xuất</span>
            </button>
          </div>
        )}

        <button
          type="button"
          onClick={() => setMenuOpen(v => !v)}
          aria-expanded={menuOpen}
          aria-haspopup="menu"
          aria-label="Mở menu tài khoản"
          className={`lib-user-trigger${menuOpen ? " is-open" : ""}`}
        >
          <div className="lib-user">
            <div className="lib-avatar" aria-hidden="true">{userInitials(profile)}</div>
            <div className="lib-user-meta lib-sidebar-label">
              <p className="lib-user-email">{profile?.display_name || profile?.email?.split("@")[0] || "Độc giả"}</p>
              <p className="lib-user-sub">{profile?.email || "Đang tải…"}</p>
            </div>
          </div>
          <svg className="lib-user-chevron lib-sidebar-label" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <polyline points="18 15 12 9 6 15" />
          </svg>
        </button>
      </div>

      {paletteOpen && (
        <div
          className="cmdk-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="Tìm kiếm nhanh workspace"
          onClick={() => setPaletteOpen(false)}
        >
          <div className="cmdk-modal" onClick={(event) => event.stopPropagation()}>
            <div className="cmdk-input-wrap">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                <circle cx="11" cy="11" r="8" />
                <line x1="21" y1="21" x2="16.65" y2="16.65" />
              </svg>
              <input
                ref={paletteInputRef}
                type="search"
                className="cmdk-input"
                value={paletteQuery}
                onChange={(event) => {
                  setPaletteQuery(event.target.value);
                  setActiveCmdIdx(0);
                }}
                onKeyDown={(event) => {
                  if (event.key === "ArrowDown") {
                    event.preventDefault();
                    setActiveCmdIdx((i) => Math.min(commandItems.length - 1, i + 1));
                  } else if (event.key === "ArrowUp") {
                    event.preventDefault();
                    setActiveCmdIdx((i) => Math.max(0, i - 1));
                  } else if (event.key === "Enter" && commandItems[activeCmdIdx]) {
                    event.preventDefault();
                    const chosen = commandItems[activeCmdIdx];
                    setPaletteOpen(false);
                    chosen.run();
                  }
                }}
                placeholder="Tìm sách, hội thoại, điều hướng hoặc đoạn văn…"
              />
              <button
                type="button"
                className="cmdk-esc"
                onClick={() => setPaletteOpen(false)}
              >
                ESC
              </button>
            </div>

            <div className="cmdk-list" role="listbox">
              {commandItems.length === 0 ? (
                <p className="cmdk-empty">
                  {searchingPassages ? "Đang tìm kiếm trong sách…" : "Không tìm thấy kết quả phù hợp."}
                </p>
              ) : (
                commandItems.map((item, idx) => (
                  <button
                    key={item.id}
                    type="button"
                    role="option"
                    aria-selected={idx === activeCmdIdx}
                    className={`cmdk-item${idx === activeCmdIdx ? " is-active" : ""}`}
                    onMouseEnter={() => setActiveCmdIdx(idx)}
                    onClick={() => {
                      setPaletteOpen(false);
                      item.run();
                    }}
                  >
                    <span className="cmdk-item-group">{item.group}</span>
                    <span className="cmdk-item-title">{item.title}</span>
                    {item.subtitle && <span className="cmdk-item-sub">{item.subtitle}</span>}
                  </button>
                ))
              )}
              {searchingPassages && commandItems.length > 0 && (
                <p className="cmdk-searching">Đang tìm đoạn văn khớp ngữ nghĩa…</p>
              )}
            </div>
          </div>
        </div>
      )}
    </aside>
  );
}
