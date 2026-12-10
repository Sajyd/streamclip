"use server";

import { getTranslations } from "next-intl/server";
import { refresh } from "next/cache";

import { api } from "@/lib/api";
import { failure, invalid, success, text, type FormState } from "@/lib/form-state";
import { authorized } from "@/lib/mutations";
import type { Onboarding } from "@/types/api";

const HIGHLIGHT_SCORES = [0.25, 0.5, 0.75] as const;

function highlightScore(raw: string): (typeof HIGHLIGHT_SCORES)[number] | null {
  return HIGHLIGHT_SCORES.find((score) => raw === String(score)) ?? null;
}

export type OnboardingPatch = {
  step?: string;
  referral_source?: string | null;
  usage?: string | null;
  software?: "obs" | "streamlabs" | null;
  social_platforms?: Array<"youtube" | "tiktok" | "instagram">;
  ingest_ready?: boolean;
  premium_choice?: "free" | "premium" | null;
  live_detected?: boolean;
  highlight_min_score?: 0.25 | 0.5 | 0.75;
  complete?: boolean;
};

export async function updateHighlightScoreAction(
  _previous: FormState,
  formData: FormData,
): Promise<FormState> {
  const t = await getTranslations("onboarding");
  const raw = text(formData, "highlight_min_score");
  const score = highlightScore(raw);
  if (score === null) {
    return invalid({ highlight_min_score: t("actionsThresholdRequired") }, { highlight_min_score: raw });
  }
  const result = await authorized((token) =>
    api<Onboarding>("/onboarding", {
      method: "PATCH",
      token,
      body: { highlight_min_score: score },
    }),
  );
  if (!result.ok) {
    return failure(result.error, { highlight_min_score: raw });
  }
  refresh();
  // React resets uncontrolled fields to the previous defaultValue after a
  // successful action. Hand the saved score back so the select remounts on it.
  return success(t("actionsThresholdSaved"), { highlight_min_score: raw });
}

export async function saveOnboardingAction(patch: OnboardingPatch): Promise<FormState & { onboarding?: Onboarding }> {
  const t = await getTranslations("onboarding");
  const result = await authorized((token) =>
    api<Onboarding>("/onboarding", { method: "PATCH", token, body: patch }),
  );
  if (!result.ok) {
    return failure(result.error);
  }
  return { status: "success", message: t("actionsProgressSaved"), onboarding: result.data };
}

export async function completeOnboardingAction(
  patch: OnboardingPatch = {},
): Promise<FormState & { onboarding?: Onboarding }> {
  const t = await getTranslations("onboarding");
  const result = await authorized((token) =>
    api<Onboarding>("/onboarding", {
      method: "PATCH",
      token,
      body: { ...patch, complete: true, step: "done" },
    }),
  );
  if (!result.ok) {
    return failure(result.error);
  }
  return { status: "success", message: t("actionsCompleted"), onboarding: result.data };
}