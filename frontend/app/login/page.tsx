import Link from "next/link";
import { Suspense } from "react";
import BrandMark from "@/components/BrandMark";
import AuthForm from "@/components/AuthForm";

export default function LoginPage() {
  return (
    <div className="auth-page">
      <header className="auth-topbar">
        <BrandMark href="/" />
        <Link href="/" className="auth-back-link">
          ← Về trang chủ
        </Link>
      </header>

      <main className="auth-main">
        <Suspense fallback={<p className="muted">Đang tải…</p>}>
          <AuthForm />
        </Suspense>
      </main>

      <footer className="auth-footer">
        <span>Folioryn · Bảo mật thư viện cá nhân và lịch sử đọc của bạn</span>
      </footer>
    </div>
  );
}
