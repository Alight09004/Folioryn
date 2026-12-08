"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, useState } from "react";
import { api, ApiError, json } from "@/lib/api";
import type { Profile } from "@/lib/types";

type AuthMode = "login" | "register";

function EyeIcon({ open }: { open: boolean }) {
  if (open) {
    return (
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94" />
        <path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19" />
        <line x1="1" y1="1" x2="23" y2="23" />
      </svg>
    );
  }
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
      <circle cx="12" cy="12" r="3" />
    </svg>
  );
}

function validateRegisterPassword(pw: string): string | null {
  if (pw.length < 8) return "Mật khẩu cần tối thiểu 8 ký tự.";
  if (!/[A-Z\p{Lu}]/u.test(pw)) return "Mật khẩu cần có ít nhất 1 chữ in hoa.";
  if (!/[^\p{L}\p{N}\s]/u.test(pw)) return "Mật khẩu cần có ít nhất 1 ký hiệu đặc biệt (ví dụ: !, @, #, $...).";
  return null;
}

function friendlyAuthError(reason: unknown): string {
  if (reason instanceof ApiError) {
    if (reason.status === 401) return "Email hoặc mật khẩu chưa đúng.";
    if (reason.status === 409) return "Email này đã được đăng ký. Bạn hãy đăng nhập nhé.";
    if (reason.status === 422) {
      if (reason.message.toLowerCase().includes("uppercase")) {
        return "Mật khẩu cần tối thiểu 8 ký tự, gồm ít nhất 1 chữ in hoa và 1 ký hiệu đặc biệt.";
      }
      return reason.message;
    }
    return reason.message;
  }
  return "Không thể kết nối tới không gian đọc.";
}

export default function AuthForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [mode, setMode] = useState<AuthMode>(params.get("mode") === "register" ? "register" : "login");

  const [loginEmail, setLoginEmail] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [showLoginPw, setShowLoginPw] = useState(false);

  const [regEmail, setRegEmail] = useState("");
  const [regPassword, setRegPassword] = useState("");
  const [showRegPw, setShowRegPw] = useState(false);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  function switchMode(next: AuthMode) {
    setMode(next);
    setError("");
  }

  async function handleLogin(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api<Profile>("/auth/login", json({ email: loginEmail, password: loginPassword }));
      router.push("/library");
      router.refresh();
    } catch (reason) {
      setError(friendlyAuthError(reason));
    } finally {
      setBusy(false);
    }
  }

  async function handleRegister(event: FormEvent) {
    event.preventDefault();
    const pwError = validateRegisterPassword(regPassword);
    if (pwError) {
      setError(pwError);
      return;
    }
    setBusy(true);
    setError("");
    try {
      await api<Profile>("/auth/register", json({ email: regEmail, password: regPassword }));
      router.push("/library");
      router.refresh();
    } catch (reason) {
      setError(friendlyAuthError(reason));
    } finally {
      setBusy(false);
    }
  }

  const isRegister = mode === "register";

  return (
    <div className="auth-spread">
      {/* Bookmarks peeking out from top of book */}
      <div className="auth-bookmarks">
        <div className="auth-bookmark-group">
          <button
            type="button"
            onClick={() => switchMode("login")}
            className={`auth-tab auth-tab-login${!isRegister ? " is-active" : ""}`}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z" />
              <path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z" />
            </svg>
            <span>Đăng nhập</span>
          </button>
          <span className="auth-tag auth-tag-warn" aria-hidden="true">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z" />
            </svg>
            <span>Ghi chú</span>
          </span>
        </div>

        <div className="auth-bookmark-group">
          <span className="auth-tag auth-tag-neutral" aria-hidden="true">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <path d="M12 3l1.9 5.8H20l-4.9 3.6 1.9 5.8L12 14.6 7 18.2l1.9-5.8L4 8.8h6.1z" />
            </svg>
            <span>Song ngữ</span>
          </span>
          <button
            type="button"
            onClick={() => switchMode("register")}
            className={`auth-tab auth-tab-register${isRegister ? " is-active" : ""}`}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z" />
              <line x1="12" y1="7" x2="12" y2="13" />
              <line x1="9" y1="10" x2="15" y2="10" />
            </svg>
            <span>Đăng ký</span>
          </button>
        </div>
      </div>

      {/* Book cover + open spread */}
      <div className="auth-book-cover">
        <div className="auth-book-pages">
          <div className="auth-spine" aria-hidden="true" />

          {/* LEFT PAGE: Login */}
          <section
            id="page-login"
            aria-label="Trang đăng nhập"
            aria-hidden={isRegister}
            className={`auth-book-page auth-book-page-left${isRegister ? " is-covered" : ""}`}
          >
            <div className="auth-page-body">
              <div className="auth-page-meta">
                <span className="auth-pill auth-pill-blue">Trang I · Đăng nhập</span>
                <span className="auth-page-num">01</span>
              </div>

              <div className="auth-heading">
                <h1>Mở lại trang sách</h1>
                <p>Đăng nhập để tiếp tục đọc song ngữ và tra cứu tri thức cá nhân.</p>
              </div>

              <form onSubmit={handleLogin} className="auth-form">
                <div className="field">
                  <label htmlFor="login-email">Email</label>
                  <input
                    id="login-email"
                    type="email"
                    required
                    autoComplete="email"
                    placeholder="ban@example.com"
                    value={loginEmail}
                    onChange={e => setLoginEmail(e.target.value)}
                  />
                </div>

                <div className="field">
                  <label htmlFor="login-password">Mật khẩu</label>
                  <div className="auth-pw-wrap">
                    <input
                      id="login-password"
                      type={showLoginPw ? "text" : "password"}
                      required
                      autoComplete="current-password"
                      placeholder="Nhập mật khẩu"
                      value={loginPassword}
                      onChange={e => setLoginPassword(e.target.value)}
                    />
                    <button
                      type="button"
                      onClick={() => setShowLoginPw(v => !v)}
                      aria-label={showLoginPw ? "Ẩn mật khẩu" : "Hiện mật khẩu"}
                      className="auth-pw-toggle"
                    >
                      <EyeIcon open={showLoginPw} />
                    </button>
                  </div>
                </div>

                {!isRegister && error && (
                  <p className="status error" role="alert">
                    {error}
                  </p>
                )}

                <button className="button auth-submit" disabled={busy} type="submit">
                  {busy && !isRegister ? "Đang đăng nhập…" : "Đăng nhập"}
                </button>
              </form>
            </div>

            <div className="auth-page-foot">
              <span className="small muted">Chưa có tài khoản?</span>
              <button type="button" onClick={() => switchMode("register")} className="auth-link-green">
                <span>Mở trang Đăng ký</span>
                <span aria-hidden="true">→</span>
              </button>
            </div>
          </section>

          {/* RIGHT PAGE: Register */}
          <section
            id="page-register"
            aria-label="Trang đăng ký"
            aria-hidden={!isRegister}
            className={`auth-book-page auth-book-page-right${!isRegister ? " is-covered" : ""}`}
          >
            <div className="auth-page-body">
              <div className="auth-page-meta">
                <span className="auth-pill auth-pill-green">Trang II · Đăng ký</span>
                <span className="auth-page-num">02</span>
              </div>

              <div className="auth-heading">
                <h2>Tạo thẻ thư viện mới</h2>
                <p>Bắt đầu lưu trữ sách ngoại văn và bản dịch Tiếng Việt riêng tư.</p>
              </div>

              <form onSubmit={handleRegister} className="auth-form">
                <div className="field">
                  <label htmlFor="reg-email">Email</label>
                  <input
                    id="reg-email"
                    type="email"
                    required
                    autoComplete="email"
                    placeholder="ban@example.com"
                    value={regEmail}
                    onChange={e => setRegEmail(e.target.value)}
                  />
                </div>

                <div className="field">
                  <label htmlFor="reg-password">Mật khẩu</label>
                  <div className="auth-pw-wrap">
                    <input
                      id="reg-password"
                      type={showRegPw ? "text" : "password"}
                      minLength={8}
                      required
                      autoComplete="new-password"
                      placeholder="Tối thiểu 8 ký tự"
                      value={regPassword}
                      onChange={e => setRegPassword(e.target.value)}
                    />
                    <button
                      type="button"
                      onClick={() => setShowRegPw(v => !v)}
                      aria-label={showRegPw ? "Ẩn mật khẩu" : "Hiện mật khẩu"}
                      className="auth-pw-toggle"
                    >
                      <EyeIcon open={showRegPw} />
                    </button>
                  </div>
                  <span className="auth-pw-hint">Tối thiểu 8 ký tự, gồm ít nhất 1 chữ in hoa và 1 ký hiệu (ví dụ: `!`, `@`, `#`).</span>
                </div>

                {isRegister && error && (
                  <p className="status error" role="alert">
                    {error}
                  </p>
                )}

                <button className="button auth-submit auth-submit-register" disabled={busy} type="submit">
                  {busy && isRegister ? "Đang tạo tài khoản…" : "Tạo tài khoản"}
                </button>
              </form>
            </div>

            <div className="auth-page-foot">
              <button type="button" onClick={() => switchMode("login")} className="auth-link-blue">
                <span aria-hidden="true">←</span>
                <span>Quay lại Đăng nhập</span>
              </button>
              <span className="small muted">Miễn phí · Riêng tư</span>
            </div>
          </section>

          {/* 3D HINGED TURNING PAGE LEAF */}
          <aside
            aria-label="Giới thiệu Folioryn"
            className={`auth-page-leaf${isRegister ? " is-flipped" : ""}`}
          >
            {/* Front face (covers Right Page in Login mode) */}
            <div className="auth-leaf-face auth-leaf-front">
              <div className="auth-overlay-top">
                <div className="auth-page-meta">
                  <span className="auth-pill auth-pill-blue">Không gian đọc song ngữ</span>
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" style={{ color: "var(--success)" }} aria-hidden="true">
                    <path d="M17 3H7c-1.1 0-2 .9-2 2v16l7-3 7 3V5c0-1.1-.9-2-2-2z" />
                  </svg>
                </div>

                <div className="auth-heading">
                  <h2>Đọc ngoại văn mượt mà bằng Tiếng Việt</h2>
                  <p>
                    Mỗi cuốn sách đều được tự động nhận diện ngôn ngữ, ghi nhớ tên nhân vật xuyên suốt và trả lời câu hỏi kèm trích dẫn gốc.
                  </p>
                </div>

                <blockquote className="auth-quote">
                  <p>“Cô bé để tâm trí lắng xuống trong trạng thái tĩnh lặng kỳ lạ, và các biểu tượng bắt đầu lên tiếng.”</p>
                  <footer>
                    <span>The Golden Compass · Ch. 11</span>
                    <span className="auth-pill auth-pill-blue">Anh – Việt</span>
                  </footer>
                </blockquote>
              </div>

              <div className="auth-overlay-cta">
                <div>
                  <p className="auth-overlay-cta-title">Lần đầu đến Folioryn?</p>
                  <p className="auth-overlay-cta-sub">Lật sang trang bên để tạo tài khoản mới.</p>
                </div>
                <button
                  type="button"
                  onClick={() => switchMode("register")}
                  className="auth-overlay-btn"
                >
                  Đăng ký
                </button>
              </div>
            </div>

            {/* Back face (covers Left Page in Register mode) */}
            <div className="auth-leaf-face auth-leaf-back">
              <div className="auth-overlay-top">
                <div className="auth-page-meta">
                  <span className="auth-pill auth-pill-green">Thẻ thư viện riêng tư</span>
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" style={{ color: "var(--primary)" }} aria-hidden="true">
                    <path d="M17 3H7c-1.1 0-2 .9-2 2v16l7-3 7 3V5c0-1.1-.9-2-2-2z" />
                  </svg>
                </div>

                <div className="auth-heading">
                  <h2>Chào mừng độc giả mới</h2>
                  <p>
                    Tạo tài khoản miễn phí để tải lên sách PDF, EPUB, TXT hoặc DOCX và bắt đầu đọc song ngữ ngay.
                  </p>
                </div>

                <blockquote className="auth-quote">
                  <p>“Thư viện của bạn luôn bắt đầu trống — mỗi cuốn sách xuất hiện đều là tác phẩm chính bạn mang vào.”</p>
                  <footer>
                    <span>Folioryn · Không gian cá nhân</span>
                    <span className="auth-pill auth-pill-green">Riêng tư</span>
                  </footer>
                </blockquote>
              </div>

              <div className="auth-overlay-cta">
                <div>
                  <p className="auth-overlay-cta-title">Đã có tài khoản?</p>
                  <p className="auth-overlay-cta-sub">Lật lại trang bên trái để đăng nhập.</p>
                </div>
                <button
                  type="button"
                  onClick={() => switchMode("login")}
                  className="auth-overlay-btn"
                >
                  Đăng nhập
                </button>
              </div>
            </div>
          </aside>
        </div>
      </div>
    </div>
  );
}
