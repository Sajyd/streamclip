"use client";

import { useActionState, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { useRouter } from "next/navigation";

import { publishClipAction } from "@/app/actions/clips";
import { tiktokCreatorInfoAction, type TikTokCreatorInfo } from "@/app/actions/social";
import { PublicationError } from "@/components/app/publication-error";
import { buttonClasses } from "@/components/ui/button";
import { useActionToast } from "@/components/ui/toast";
import { idleState, type FormState } from "@/lib/form-state";
import { cx } from "@/lib/format";

const MUSIC_URL = "https://www.tiktok.com/legal/page/global/music-usage-confirmation/en";
const BRANDED_URL = "https://www.tiktok.com/legal/page/global/bc-policy/en";

const PRIVACY_KEYS = {
  PUBLIC_TO_EVERYONE: "tiktokPrivacyPublic",
  MUTUAL_FOLLOW_FRIENDS: "tiktokPrivacyFriends",
  FOLLOWER_OF_CREATOR: "tiktokPrivacyFollowers",
  SELF_ONLY: "tiktokPrivacyOnlyMe",
} as const;

function privacyLabel(
  value: string,
  t: (key: (typeof PRIVACY_KEYS)[keyof typeof PRIVACY_KEYS]) => string,
): string {
  const key = PRIVACY_KEYS[value as keyof typeof PRIVACY_KEYS];
  return key ? t(key) : value;
}

export function TikTokPostForm({
  clipId,
  defaultTitle,
  showPreview = false,
  onDone,
}: {
  clipId: string;
  defaultTitle: string;
  showPreview?: boolean;
  onDone?: () => void;
}) {
  const t = useTranslations("clipsUi");
  const [open, setOpen] = useState(false);
  const [info, setInfo] = useState<TikTokCreatorInfo | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [title, setTitle] = useState(defaultTitle);
  const [privacy, setPrivacy] = useState("");
  const [allowComment, setAllowComment] = useState(false);
  const [allowDuet, setAllowDuet] = useState(false);
  const [allowStitch, setAllowStitch] = useState(false);
  const [disclose, setDisclose] = useState(false);
  const [brandOrganic, setBrandOrganic] = useState(false);
  const [brandContent, setBrandContent] = useState(false);
  const [state, formAction, pending] = useActionState(publishClipAction, idleState as FormState);
  useActionToast(state);
  const reported = useRef(false);
  useEffect(() => {
    if (state.status === "success" && !reported.current) {
      reported.current = true;
      onDone?.();
    }
  }, [onDone, state.status]);

  function toggleForm() {
    setOpen(!open);
    if (open) return;
    setInfo(null);
    setLoading(true);
    setLoadError(null);
    setPrivacy("");
    setAllowComment(false);
    setAllowDuet(false);
    setAllowStitch(false);
    setDisclose(false);
    setBrandOrganic(false);
    setBrandContent(false);
    setTitle(defaultTitle);
  }

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    tiktokCreatorInfoAction(clipId).then((result) => {
      if (controller.signal.aborted) return;
      setLoading(false);
      if (!result.ok) {
        setInfo(null);
        setLoadError(result.message);
        return;
      }
      setInfo(result.info);
    });
    return () => controller.abort();
  }, [open, clipId]);

  const commercialInvalid = disclose && !brandOrganic && !brandContent;
  const blocked =
    !info || !info.canPost || info.watermarked || info.durationExceedsMax || Boolean(info.blockReason);
  const submitting = pending || state.status === "success";
  const canSubmit = Boolean(info) && !blocked && privacy !== "" && !commercialInvalid && !submitting;
  const brandedDeclaration = brandContent;
  const hover = commercialInvalid ? t("tiktokNeedDisclosure") : undefined;

  return (
    <div className="flex w-full max-w-md flex-col items-end">
      <button
        type="button"
        className={buttonClasses({ variant: "secondary", size: "sm" })}
        onClick={toggleForm}
        disabled={submitting}
      >
        {open ? t("tiktokClose") : t("tiktokPost")}
      </button>
      {open ? (
        <form
          action={(formData) => {
            const local = String(formData.get("scheduled_local") ?? "");
            if (local) {
              const date = new Date(local);
              if (!Number.isNaN(date.getTime())) formData.set("scheduled_at", date.toISOString());
            }
            formAction(formData);
          }}
          className="mt-3 w-full space-y-4 rounded-2xl border border-white/10 bg-ink-950/70 p-4 text-left"
        >
          <input type="hidden" name="clip_id" value={clipId} />
          <input type="hidden" name="platform" value="tiktok" />

          {loading ? <p className="text-sm text-ink-300">{t("tiktokLoading")}</p> : null}
          {loadError ? <PublicationError platform="tiktok" message={loadError} /> : null}

          {info ? (
            <>
              <div className="flex items-center gap-3">
                {info.avatarUrl ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    src={info.avatarUrl}
                    alt=""
                    className="size-10 rounded-full object-cover"
                  />
                ) : null}
                <div>
                  <p className="text-xs text-ink-400">{t("tiktokPostingTo")}</p>
                  <p className="font-medium text-white">{info.nickname || info.username}</p>
                </div>
              </div>

              {info.watermarked ? (
                <p className="text-sm text-warn-300">
                  {t("tiktokWatermark")}{" "}
                  {info.highlightId ? (
                    <a href={`/highlights/${info.highlightId}`} className="underline">
                      {t("tiktokOpenHighlight")}
                    </a>
                  ) : null}
                </p>
              ) : null}
              {info.durationExceedsMax ? (
                <p className="text-sm text-warn-300">
                  {t("tiktokDuration", { max: info.maxDurationSec })}
                </p>
              ) : null}
              {info.blockReason ? <PublicationError platform="tiktok" message={info.blockReason} /> : null}
              {showPreview && info.previewUrl ? (
                <video
                  controls
                  playsInline
                  preload="metadata"
                  aria-label={t("tiktokPreview")}
                  src={info.previewUrl}
                  className="mx-auto max-h-80 max-w-full rounded-lg bg-black"
                />
              ) : null}

              <label className="block space-y-1">
                <span className="text-xs font-medium text-ink-300">{t("tiktokTitle")}</span>
                <input
                  name="title"
                  value={title}
                  maxLength={150}
                  onChange={(event) => setTitle(event.target.value)}
                  className="w-full rounded-xl border border-white/10 bg-ink-900 px-3 py-2 text-sm text-white"
                />
              </label>

              <label className="block space-y-1">
                <span className="text-xs font-medium text-ink-300">{t("tiktokPrivacy")}</span>
                <select
                  name="privacy_level"
                  value={privacy}
                  onChange={(event) => setPrivacy(event.target.value)}
                  className="w-full rounded-xl border border-white/10 bg-ink-900 px-3 py-2 text-sm text-white"
                >
                  <option value="">{t("tiktokPrivacyPlaceholder")}</option>
                  {info.privacyOptions.map((option) => {
                    const privateBlocked = option === "SELF_ONLY" && brandContent;
                    return (
                      <option key={option} value={option} disabled={privateBlocked}>
                        {privacyLabel(option, t)}
                      </option>
                    );
                  })}
                </select>
              </label>

              <fieldset className="space-y-2">
                <legend className="text-xs font-medium text-ink-300">{t("tiktokInteractions")}</legend>
                <Interaction
                  name="allow_comment"
                  label={t("tiktokAllowComment")}
                  checked={allowComment}
                  disabled={info.commentDisabled}
                  disabledHint={t("tiktokInteractionDisabled")}
                  onChange={setAllowComment}
                />
                <Interaction
                  name="allow_duet"
                  label={t("tiktokAllowDuet")}
                  checked={allowDuet}
                  disabled={info.duetDisabled}
                  disabledHint={t("tiktokInteractionDisabled")}
                  onChange={setAllowDuet}
                />
                <Interaction
                  name="allow_stitch"
                  label={t("tiktokAllowStitch")}
                  checked={allowStitch}
                  disabled={info.stitchDisabled}
                  disabledHint={t("tiktokInteractionDisabled")}
                  onChange={setAllowStitch}
                />
              </fieldset>

              <label className="flex items-start gap-2 text-sm text-white">
                <input
                  type="checkbox"
                  name="disclose_commercial"
                  checked={disclose}
                  onChange={(event) => {
                    const next = event.target.checked;
                    setDisclose(next);
                    if (!next) {
                      setBrandOrganic(false);
                      setBrandContent(false);
                    }
                  }}
                  className="mt-1"
                />
                <span>{t("tiktokCommercial")}</span>
              </label>

              {disclose ? (
                <div className="space-y-2 pl-6">
                  <label className="flex items-start gap-2 text-sm text-white">
                    <input
                      type="checkbox"
                      name="brand_organic"
                      checked={brandOrganic}
                      onChange={(event) => setBrandOrganic(event.target.checked)}
                      className="mt-1"
                    />
                    <span>{t("tiktokYourBrand")}</span>
                  </label>
                  <span title={privacy === "SELF_ONLY" ? t("tiktokBrandedPrivate") : undefined}>
                    <label
                      className={cx(
                        "flex items-start gap-2 text-sm text-white",
                        privacy === "SELF_ONLY" && "cursor-not-allowed opacity-40",
                      )}
                    >
                      <input
                        type="checkbox"
                        name="brand_content"
                        checked={brandContent}
                        disabled={privacy === "SELF_ONLY"}
                        onChange={(event) => setBrandContent(event.target.checked)}
                        className="mt-1"
                      />
                      <span>{t("tiktokBranded")}</span>
                    </label>
                  </span>
                  {brandOrganic && !brandContent ? (
                    <p className="text-xs text-ink-300">{t("tiktokPromoLabel")}</p>
                  ) : null}
                  {brandContent ? <p className="text-xs text-ink-300">{t("tiktokPaidLabel")}</p> : null}
                </div>
              ) : null}

              <label className="block space-y-1">
                <span className="text-xs font-medium text-ink-300">
                  {t("tiktokSchedule")} <span className="text-ink-500">({t("tiktokScheduleOptional")})</span>
                </span>
                <input
                  type="datetime-local"
                  name="scheduled_local"
                  className="w-full rounded-xl border border-white/10 bg-ink-900 px-3 py-2 text-sm text-white"
                />
              </label>

              <p className="text-xs leading-relaxed text-ink-300">{t("tiktokProcessing")}</p>
              <p className="text-xs leading-relaxed text-ink-200">
                {brandedDeclaration ? t("tiktokDeclarationBeforeBranded") : t("tiktokDeclarationBefore")}{" "}
                {brandedDeclaration ? (
                  <>
                    <a href={BRANDED_URL} target="_blank" rel="noreferrer" className="underline">
                      Branded Content Policy
                    </a>{" "}
                    {t("tiktokDeclarationAnd")}{" "}
                  </>
                ) : null}
                <a href={MUSIC_URL} target="_blank" rel="noreferrer" className="underline">
                  Music Usage Confirmation
                </a>
                .
              </p>

              <button
                type="submit"
                disabled={!canSubmit}
                title={hover}
                className={buttonClasses({ className: "w-full" })}
              >
                {submitting ? t("sending") : t("tiktokPublish")}
              </button>
            </>
          ) : null}
        </form>
      ) : null}
    </div>
  );
}

export function TikTokCalendarPost({
  clips,
}: {
  clips: Array<{ id: string; title: string; download_available: boolean }>;
}) {
  const t = useTranslations("clipsUi");
  const router = useRouter();
  const ready = clips.filter((clip) => clip.download_available);
  const [clipId, setClipId] = useState(ready[0]?.id ?? "");
  const selected = ready.find((clip) => clip.id === clipId) ?? ready[0];
  if (ready.length === 0) return null;
  return (
    <section className="surface space-y-4 p-5 sm:p-6">
      <div>
        <h2 className="font-semibold text-white">{t("tiktokCalendarTitle")}</h2>
        <p className="mt-1 text-sm text-ink-300">{t("tiktokCalendarBody")}</p>
      </div>
      <label className="block space-y-1">
        <span className="text-xs font-medium text-ink-300">{t("tiktokChooseClip")}</span>
        <select
          value={selected?.id}
          onChange={(event) => setClipId(event.target.value)}
          className="w-full max-w-md rounded-xl border border-white/10 bg-ink-900 px-3 py-2 text-sm text-white"
        >
          {ready.map((clip) => (
            <option key={clip.id} value={clip.id}>
              {clip.title}
            </option>
          ))}
        </select>
      </label>
      {selected ? (
        <TikTokPostForm
          key={selected.id}
          clipId={selected.id}
          defaultTitle={selected.title}
          showPreview
          onDone={() => router.refresh()}
        />
      ) : null}
    </section>
  );
}

function Interaction({
  name,
  label,
  checked,
  disabled,
  disabledHint,
  onChange,
}: {
  name: string;
  label: string;
  checked: boolean;
  disabled: boolean;
  disabledHint: string;
  onChange: (value: boolean) => void;
}) {
  return (
    <span title={disabled ? disabledHint : undefined} className="block">
      <label
        className={cx(
          "flex items-center gap-2 text-sm text-white",
          disabled && "cursor-not-allowed opacity-40",
        )}
      >
        <input
          type="checkbox"
          name={name}
          checked={checked}
          disabled={disabled}
          onChange={(event) => onChange(event.target.checked)}
        />
        {label}
      </label>
    </span>
  );
}
