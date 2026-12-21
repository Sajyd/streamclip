import { useTranslations } from "next-intl";

// Existing failed publications can carry machine codes from older workers.
export function PublicationError({
  message,
  platform,
  inSettings = false,
}: {
  message: string;
  platform: string;
  inSettings?: boolean;
}) {
  const t = useTranslations("social");
  const needsConnection = /reconnect|jeton|non connecté|access_token_invalid|scope_not_authorized/i.test(message);
  let detail = message;
  if (platform === "tiktok" && message.includes("spam_risk_too_many_pending_share")) {
    detail = t("tiktokInboxLimit");
  } else if (platform === "tiktok" && message.includes("unaudited_client_can_only_post_to_private_accounts")) {
    detail = t("tiktokDirectUnavailable");
  }
  return (
    <p className="text-sm break-words text-warn-400">
      {detail}
      {needsConnection && !inSettings ? (
        <a href={`/settings#social-${platform}`} className="ml-1 underline">
          {t("reconnect")}
        </a>
      ) : null}
    </p>
  );
}
