"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, useState } from "react";
import { api, ApiError, json } from "@/lib/api";
import type { Profile } from "@/lib/types";

export default function AuthForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [register, setRegister] = useState(params.get("mode") === "register");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError("");
    try {
      await api<Profile>(register ? "/auth/register" : "/auth/login", json({ email, password }));
      router.push("/library"); router.refresh();
    } catch (reason) {
      setError(reason instanceof ApiError ? reason.message : "Unable to connect to the workspace.");
    } finally { setBusy(false); }
  }

  return <section className="auth-panel">
    <p className="eyebrow">Your private shelf</p>
    <h1>{register ? "Begin with an empty library." : "Welcome back."}</h1>
    <p className="muted">{register ? "Only books you upload will appear here." : "Return to your books and translations."}</p>
    <form onSubmit={submit}>
      <div className="field"><label htmlFor="email">Email</label><input id="email" type="email" autoComplete="email" required value={email} onChange={e => setEmail(e.target.value)} /></div>
      <div className="field"><label htmlFor="password">Password</label><input id="password" type="password" minLength={12} autoComplete={register ? "new-password" : "current-password"} required value={password} onChange={e => setPassword(e.target.value)} /></div>
      {error && <p className="status error" role="alert">{error}</p>}
      <button className="button" disabled={busy} type="submit">{busy ? "Please wait…" : register ? "Create private library" : "Sign in"}</button>
    </form>
    <p className="small" style={{marginTop: 24}}>{register ? "Already have a library?" : "New to Folioryn?"} <button type="button" className="button quiet" onClick={() => { setRegister(!register); setError(""); }}>{register ? "Sign in" : "Create one"}</button></p>
  </section>;
}
