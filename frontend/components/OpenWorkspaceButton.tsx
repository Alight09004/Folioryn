"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { MouseEvent, useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { Profile } from "@/lib/types";

type OpenWorkspaceButtonProps = {
  className?: string;
  children: React.ReactNode;
};

/**
 * Navigates directly to `/library` when the user already has an active session,
 * or to `/login?mode=register` when unauthenticated.
 */
export default function OpenWorkspaceButton({ className = "button", children }: OpenWorkspaceButtonProps) {
  const router = useRouter();
  const [target, setTarget] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);

  useEffect(() => {
    let active = true;
    api<Profile>("/auth/me")
      .then(() => { if (active) setTarget("/library"); })
      .catch(() => { if (active) setTarget("/login?mode=register"); });
    return () => { active = false; };
  }, []);

  async function handleClick(event: MouseEvent<HTMLAnchorElement>) {
    if (target) return;
    event.preventDefault();
    if (checking) return;
    setChecking(true);
    try {
      await api<Profile>("/auth/me");
      router.push("/library");
    } catch {
      router.push("/login?mode=register");
    } finally {
      setChecking(false);
    }
  }

  return (
    <Link
      href={target || "/login?mode=register"}
      onClick={handleClick}
      className={className}
      aria-busy={checking}
    >
      {children}
    </Link>
  );
}
