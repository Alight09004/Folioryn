"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import BrandMark from "@/components/BrandMark";
import { languageName, statusName } from "@/components/book/bookHelpers";
import { api } from "@/lib/api";
import type { Book } from "@/lib/types";

export default function NotFound() {
  const [recentBooks, setRecentBooks] = useState<Book[]>([]);

  useEffect(() => {
    let active = true;
    api<{ books: Book[] }>("/storage/books?limit=3")
      .then((res) => {
        if (active && Array.isArray(res.books)) {
          setRecentBooks(res.books.slice(0, 3));
        }
      })
      .catch(() => {
        // Silent fallback when user is signed out or library is unavailable
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <div className="nf-shell">
      <header className="nf-header">
        <BrandMark href="/" />
        <nav aria-label="Điều hướng nhanh" className="nf-nav">
          <Link href="/" className="nf-nav-link">
            Trang chủ
          </Link>
          <Link href="/library" className="nf-nav-btn">
            Thư viện
          </Link>
        </nav>
      </header>

      <main className="nf-main">
        <div className="nf-center">
          <div className="nf-illustration" aria-hidden="true">
            <svg viewBox="0 0 160 128" fill="none">
              <ellipse cx="80" cy="112" rx="64" ry="8" className="nf-svg-shadow" />
              <path d="M44 12h14v22l-7-5-7 5V12z" className="nf-svg-tab-blue" strokeWidth="1.5" />
              <path d="M102 10h14v24l-7-5-7 5V10z" className="nf-svg-tab-green" strokeWidth="1.5" />
              <rect x="18" y="26" width="124" height="80" rx="8" className="nf-svg-cover" />
              <path d="M24 30h53c2 0 3 1 3 3v68c-16-4-38-4-56 0V30z" className="nf-svg-page-left" strokeWidth="1.5" />
              <path d="M136 30H83c-2 0-3 1-3 3v68c16-4 38-4 56 0V30z" className="nf-svg-page-right" strokeWidth="1.5" />
              <line x1="80" y1="31" x2="80" y2="101" className="nf-svg-spine" strokeWidth="1.5" />
              <line x1="34" y1="46" x2="68" y2="46" className="nf-svg-line" strokeWidth="2" strokeLinecap="round" />
              <line x1="34" y1="56" x2="62" y2="56" className="nf-svg-line" strokeWidth="2" strokeLinecap="round" />
              <line x1="34" y1="66" x2="54" y2="66" className="nf-svg-line" strokeWidth="2" strokeLinecap="round" />
              <rect x="92" y="44" width="34" height="22" rx="4" className="nf-svg-stamp-box" strokeWidth="1" />
              <text x="109" y="59" textAnchor="middle" fontSize="11" fontWeight="600" className="nf-svg-stamp-text">
                404
              </text>
              <line x1="92" y1="76" x2="124" y2="76" className="nf-svg-line" strokeWidth="2" strokeLinecap="round" />
              <line x1="92" y1="84" x2="116" y2="84" className="nf-svg-line" strokeWidth="2" strokeLinecap="round" />
            </svg>
          </div>

          <div className="nf-copy">
            <span className="nf-badge">Lỗi 404 · Trang thất lạc</span>
            <h1>Trang sách bạn tìm không có trong thư viện</h1>
            <p>
              Có thể đường dẫn đã thay đổi, chương sách chưa được tải lên hoặc địa chỉ bạn nhập bị
              sai chính tả.
            </p>
          </div>

          <div className="nf-actions">
            <Link href="/library" className="button">
              Quay về Thư viện
            </Link>
            <Link href="/" className="button quiet">
              Về Trang chủ
            </Link>
          </div>

          {recentBooks.length > 0 && (
            <section aria-label="Tiếp tục đọc gần đây" className="nf-recent">
              <div className="nf-recent-head">
                <span>Hoặc mở nhanh sách trong thư viện của bạn</span>
                <Link href="/library" className="nf-recent-link">
                  Xem toàn bộ thư viện →
                </Link>
              </div>
              <div className="nf-recent-grid">
                {recentBooks.map((book) => {
                  const isReady = book.status === "ready";
                  return (
                    <Link key={book.id} href={`/books/${book.id}`} className="nf-recent-card">
                      <div>
                        <strong>{book.title || book.filename}</strong>
                        <p>{book.author || languageName(book.source_language)}</p>
                      </div>
                      <div className="nf-recent-meta">
                        <span className={`nf-status ${isReady ? "is-success" : "is-info"}`}>
                          {statusName(isReady ? "ready" : book.extraction_status || book.status)}
                        </span>
                        {book.source_format && (
                          <span className="nf-fmt">{book.source_format.toUpperCase()}</span>
                        )}
                      </div>
                    </Link>
                  );
                })}
              </div>
            </section>
          )}
        </div>
      </main>

      <footer className="nf-footer">
        <span>Folioryn · Không gian đọc sách song ngữ &amp; tri thức AI</span>
        <Link href="/settings">Cài đặt</Link>
      </footer>
    </div>
  );
}
