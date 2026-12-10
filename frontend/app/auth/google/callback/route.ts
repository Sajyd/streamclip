import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import type { NextRequest } from "next/server";

import { api } from "@/lib/api";
import { safeNextPath, writeSession } from "@/lib/session";
import type { GoogleAuthResponse } from "@/types/api";

/**
 * Google returns here. The code is exchanged by the API, which creates the
 * account or signs the existing one in. Session cookies are written before
 * the visitor lands in the app.
 */
export async function GET(request: NextRequest) {
  const params = request.nextUrl.searchParams;
  if (params.get("error")) {
    redirect("/login?reason=google-denied");
  }
  const code = params.get("code");
  const state = params.get("state");
  if (!code || !state) {
    redirect("/login?reason=google-failed");
  }

  const result = await api<GoogleAuthResponse>("/auth/google/callback", {
    method: "POST",
    body: { code, state },
  });
  if (!result.ok) {
    const codeName = result.error.code;
    if (codeName === "terms_required") {
      redirect("/register?reason=google-terms");
    }
    if (codeName === "account_suspended") {
      redirect("/login?reason=suspended");
    }
    if (codeName === "registration_closed") {
      redirect("/login?reason=google-failed");
    }
    redirect("/login?reason=google-failed");
  }

  writeSession(await cookies(), result.data.tokens);
  redirect(result.data.created ? "/onboarding" : safeNextPath(result.data.next_path));
}
