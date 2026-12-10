import { redirect } from "next/navigation";
import type { NextRequest } from "next/server";

import { api } from "@/lib/api";
import { safeNextPath } from "@/lib/session";

/**
 * Starts Google OAuth. The API builds the authorize URL so the client secret
 * never reaches the browser. Google then returns to /auth/google/callback.
 */
export async function GET(request: NextRequest) {
  const acceptTerms = request.nextUrl.searchParams.get("accept_terms") === "1";
  const next = safeNextPath(request.nextUrl.searchParams.get("next"), "");
  const result = await api<{ authorize_url: string }>("/auth/google/start", {
    method: "POST",
    body: { accept_terms: acceptTerms, next: next || null },
  });
  if (!result.ok) {
    const reason =
      result.error.code === "google_oauth_unavailable" ? "google-unavailable" : "google-failed";
    redirect(acceptTerms ? `/register?reason=${reason}` : `/login?reason=${reason}`);
  }
  redirect(result.data.authorize_url);
}
