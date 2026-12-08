import Link from "next/link";
import AuthForm from "@/components/AuthForm";
import { Suspense } from "react";

export default function LoginPage() {
  return <div className="shell">
    <header className="topbar"><Link className="brand" href="/">Folioryn</Link></header>
    <main className="auth-wrap"><Suspense fallback={<p>Loading sign in…</p>}><AuthForm /></Suspense></main>
  </div>;
}
