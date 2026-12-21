import type { ClipPublication } from "@/types/api";

// A provider can accept the file while still requiring action (e.g. a private
// upload or a TikTok inbox delivery). A second submission would duplicate it.
export function canSubmitPublication(item?: ClipPublication): boolean {
  if (!item) return true;
  if (item.has_remote_post || item.external_url) return false;
  return ["draft", "failed", "manual_required", "canceled"].includes(item.status);
}

export function isPublishing(item: ClipPublication): boolean {
  return ["queued", "uploading", "processing"].includes(item.status);
}

// Callback query parameters are untrusted. Select a local message instead of
// reflecting arbitrary provider or URL text into a signed-in account page.
export function connectionErrorKey(code: string, platform: string, reason: string) {
  if (["access_denied", "user_denied", "user_cancelled"].includes(code)) return "accessDenied";
  if (code === "oauth_state_invalid" || code === "missing_code" || /expiré|déjà utilisé/i.test(reason)) {
    return "authorizationExpired";
  }
  if (code === "oauth_exchange_unavailable" || /indisponible|interrompue/i.test(reason)) {
    return "tryLater";
  }
  if (/redirect|redirection/i.test(reason)) return "redirectMismatch";
  if (code === "oauth_credentials_missing" || /secret|identifiants/i.test(reason)) {
    return "credentialsMissing";
  }
  if (platform === "instagram" || /instagram/i.test(reason)) return "instagramRequirements";
  return "authorizeAgain";
}
