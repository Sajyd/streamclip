"use client";

import { useActionState, useEffect, useState, type FormEvent } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useRouter } from "next/navigation";

import {
  issueIngestKeyAction,
  revokeIngestKeyAction,
  rotateIngestKeyAction,
  saveIngestSourceAction,
  type IssueKeyState,
} from "@/app/actions/ingest";
import { LiveSlotTabs } from "@/components/app/live-slot-tabs";
import { buttonClasses } from "@/components/ui/button";
import { Form, SubmitButton } from "@/components/ui/form";
import { toast, useActionToast } from "@/components/ui/toast";
import { Notice } from "@/components/ui/primitives";
import { idleState, type FormState } from "@/lib/form-state";
import { type Locale } from "@/i18n/config";
import { cx, formatDateTime } from "@/lib/format";
import {
  detectPlatformFromInput,
  PLATFORM_LABELS,
  PLATFORM_PLACEHOLDERS,
} from "@/lib/stream-source";
import type { IngestPlatform, IngestSource, StreamKey } from "@/types/api";

const INITIAL: IssueKeyState = { ...idleState };

/** Full-value copy field — long keys must wrap, never truncate. */
export function CopyField({ label, value }: { label: string; value: string }) {
  const tc = useTranslations("common");
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs font-medium tracking-wide text-ink-400 uppercase">{label}</p>
        <button
          type="button"
          className="shrink-0 text-xs font-medium text-brand-300 hover:text-brand-200"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(value);
              toast(tc("copied"), "success");
            } catch {
              toast(tc("copyFailed"), "error");
            }
          }}
        >
          {tc("copy")}
        </button>
      </div>
      <code className="block max-h-40 overflow-y-auto rounded-lg border border-ink-700 bg-ink-950 px-3 py-2 font-mono text-sm leading-relaxed break-all whitespace-pre-wrap text-ink-100 select-all">
        {value}
      </code>
    </div>
  );
}

function PendingButton({
  pending,
  pendingLabel,
  children,
  variant = "primary",
}: {
  pending: boolean;
  pendingLabel: string;
  children: React.ReactNode;
  variant?: "primary" | "secondary" | "danger";
}) {
  return (
    <button type="submit" disabled={pending} className={buttonClasses({ variant })}>
      {pending ? pendingLabel : children}
    </button>
  );
}

function IssueOrRotateForm({
  action,
  submitLabel,
  pendingLabel,
  defaultLabel,
  onIssued,
}: {
  action: (state: IssueKeyState, formData: FormData) => Promise<IssueKeyState>;
  submitLabel: string;
  pendingLabel: string;
  defaultLabel?: string;
  onIssued?: (key: StreamKey) => void;
}) {
  const [state, formAction, pending] = useActionState(action, INITIAL);
  const issued = state.key;
  useActionToast(state);

  useEffect(() => {
    if (issued?.stream_key) {
      onIssued?.(issued);
    }
  }, [issued, onIssued]);

  const t = useTranslations("ingest");
  return (
    <div className="space-y-4">
      <form action={formAction} className="space-y-4">
        <label className="block space-y-1.5 text-sm">
          <span className="font-medium text-ink-200">{t("labelOptional")}</span>
          <input
            name="label"
            maxLength={80}
            defaultValue={defaultLabel ?? state.values?.label ?? ""}
            placeholder={t("labelPlaceholder")}
            className={cx(
              "h-10 w-full rounded-lg border border-ink-700 bg-ink-950 px-3 text-ink-100",
              "placeholder:text-ink-500 focus:border-brand-400 focus:outline-none",
            )}
          />
        </label>
        <PendingButton pending={pending} pendingLabel={pendingLabel}>
          {submitLabel}
        </PendingButton>
      </form>
    </div>
  );
}

const selectClass =
  "mt-1.5 block w-full rounded-lg border border-ink-600 bg-ink-900 px-3 py-2.5 text-sm text-ink-100";

const inputClass =
  "mt-1.5 block w-full rounded-lg border border-ink-600 bg-ink-900 px-3 py-2.5 text-sm text-ink-100 placeholder:text-ink-500";

const PLATFORM_OPTIONS = [
  { id: "twitch", label: "Twitch" },
  { id: "youtube", label: "YouTube" },
  { id: "kick", label: "Kick" },
  { id: "tiktok", label: "TikTok" },
] as const;

function slotInputValue(slot: IngestSource["slots"][number]): string {
  return (slot.stream_url || slot.channel || "").trim();
}

/** Channel name and video source — tabs + optional + up to the plan ceiling. */
export function IngestSourceForm({
  source,
  activeSlot = 0,
  onActiveSlotChange,
}: {
  source: IngestSource;
  activeSlot?: number;
  onActiveSlotChange?: (index: number) => void;
}) {
  const router = useRouter();
  const t = useTranslations("ingest");
  const tl = useTranslations("liveUi");
  const maxSlots = Math.max(1, source.max_slots || source.slot_count || 1);
  const [saving, setSaving] = useState(false);
  const [slotCount, setSlotCount] = useState(() =>
    Math.max(1, Math.min(maxSlots, source.slots.length || 1)),
  );
  const [channels, setChannels] = useState(() => {
    const base = source.slots.map((slot) => slotInputValue(slot));
    while (base.length < slotCount) base.push("");
    return base.slice(0, slotCount);
  });
  const [platforms, setPlatforms] = useState<IngestPlatform[]>(() => {
    const base = source.slots.map((slot) => slot.platform || "twitch");
    while (base.length < slotCount) base.push("twitch");
    return base.slice(0, slotCount) as IngestPlatform[];
  });
  const [modes, setModes] = useState(() => {
    const base = source.slots.map((slot) => slot.mode || "watch");
    while (base.length < slotCount) base.push("watch");
    return base.slice(0, slotCount) as Array<"watch" | "rtmp">;
  });
  const [active, setActive] = useState(() =>
    Math.min(Math.max(0, activeSlot), Math.max(0, slotCount - 1)),
  );
  const [seenSlot, setSeenSlot] = useState(activeSlot);
  if (activeSlot !== seenSlot) {
    setSeenSlot(activeSlot);
    const next = Math.min(Math.max(0, activeSlot), Math.max(0, slotCount - 1));
    if (next !== active) setActive(next);
  }

  const problems = source.slots.flatMap((slot, index) => {
    const prefix = maxSlots > 1 ? tl("slotProblemPrefix", { n: index + 1 }) : "";
    return [slot.channel_error, slot.chat_error]
      .filter(Boolean)
      .map((line) => `${prefix}${line}`);
  });
  const problemKey = problems.join("\n");

  useEffect(() => {
    if (!problemKey) return;
    const timer = window.setTimeout(() => {
      for (const line of problemKey.split("\n")) toast(line, "error");
    }, 0);
    return () => window.clearTimeout(timer);
  }, [problemKey]);

  useEffect(() => {
    onActiveSlotChange?.(active);
  }, [active, onActiveSlotChange]);

  const sourceKey = source.slots
    .map((slot) => `${slot.mode}:${slot.platform}:${slotInputValue(slot)}`)
    .join("\0");

  useEffect(() => {
    const count = Math.max(1, Math.min(maxSlots, source.slots.length || 1));
    const nextChannels = source.slots.map((slot) => slotInputValue(slot));
    const nextPlatforms = source.slots.map((slot) => slot.platform || "twitch");
    const nextModes = source.slots.map((slot) => slot.mode || "watch");
    while (nextChannels.length < count) nextChannels.push("");
    while (nextPlatforms.length < count) nextPlatforms.push("twitch");
    while (nextModes.length < count) nextModes.push("watch");
    setSlotCount(count);
    setChannels(nextChannels.slice(0, count));
    setPlatforms(nextPlatforms.slice(0, count) as IngestPlatform[]);
    setModes(nextModes.slice(0, count) as Array<"watch" | "rtmp">);
    setActive((current) => Math.min(current, Math.max(0, count - 1)));
    // Apply a new server snapshot. A stale refresh keeps the same key, so a
    // URL just saved is not replaced by the previous one.
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed by sourceKey
  }, [sourceKey, maxSlots]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData();
    data.set("slot_count", String(slotCount));
    for (let i = 0; i < slotCount; i += 1) {
      data.set(`channel_${i}`, (channels[i] ?? "").trim());
      data.set(`platform_${i}`, platforms[i] ?? "twitch");
      data.set(`mode_${i}`, modes[i] ?? "watch");
    }
    setSaving(true);
    try {
      const result = await saveIngestSourceAction(idleState, data);
      if (result.status === "error") {
        toast(result.message ?? t("save"), "error");
        return;
      }
      setChannels((current) => current.map((value) => value.trim()));
      toast(result.message ?? t("save"), "success");
    } finally {
      setSaving(false);
    }
    router.refresh();
  }

  function onChannelChange(index: number, value: string) {
    setChannels((current) => current.map((item, i) => (i === index ? value : item)));
    const detected = detectPlatformFromInput(value);
    if (detected) {
      setPlatforms((current) => current.map((item, i) => (i === index ? detected : item)));
    }
  }

  async function removeSlot(index: number) {
    if (maxSlots <= 1 || slotCount <= 1 || saving) return;
    const nextCount = slotCount - 1;
    const nextChannels = channels.filter((_, i) => i !== index);
    const nextPlatforms = platforms.filter((_, i) => i !== index);
    const nextModes = modes.filter((_, i) => i !== index);
    const removed = (channels[index] ?? "").trim();
    setSlotCount(nextCount);
    setChannels(nextChannels);
    setPlatforms(nextPlatforms);
    setModes(nextModes);
    const nextActive = Math.min(index, nextCount - 1);
    setActive(nextActive);
    onActiveSlotChange?.(nextActive);
    if (removed.length < 2) return;

    const packed = nextChannels
      .map((value, i) => ({
        channel: value.trim(),
        platform: nextPlatforms[i] ?? "twitch",
        mode: nextModes[i] ?? "watch",
      }))
      .filter((item) => item.channel.length >= 2);
    if (!packed.length) {
      toast(t("save"), "error");
      setSlotCount(slotCount);
      setChannels(channels);
      setPlatforms(platforms);
      setModes(modes);
      setActive(index);
      onActiveSlotChange?.(index);
      return;
    }
    const data = new FormData();
    data.set("slot_count", String(packed.length));
    packed.forEach((item, i) => {
      data.set(`channel_${i}`, item.channel);
      data.set(`platform_${i}`, item.platform);
      data.set(`mode_${i}`, item.mode);
    });
    setSaving(true);
    try {
      const result = await saveIngestSourceAction(idleState, data);
      if (result.status === "error") {
        toast(result.message ?? t("save"), "error");
        setSlotCount(slotCount);
        setChannels(channels);
        setPlatforms(platforms);
        setModes(modes);
        setActive(index);
        onActiveSlotChange?.(index);
        return;
      }
      toast(result.message ?? t("save"), "success");
    } finally {
      setSaving(false);
    }
    router.refresh();
  }

  function addSlot() {
    if (slotCount >= maxSlots) return;
    setChannels((current) => [...current, ""]);
    setPlatforms((current) => [...current, "twitch"]);
    setModes((current) => [...current, "watch"]);
    const next = slotCount;
    setSlotCount(next + 1);
    setActive(next);
    onActiveSlotChange?.(next);
  }

  const index = Math.min(active, Math.max(0, slotCount - 1));
  const platform = platforms[index] ?? "twitch";
  const fromUrl = Boolean(detectPlatformFromInput(channels[index] ?? ""));

  return (
    <form onSubmit={submit} className="space-y-4">
      <input type="hidden" name="slot_count" value={slotCount} />
      {Array.from({ length: slotCount }, (_, i) => (
        <div key={i} className={i === index ? "contents" : "hidden"}>
          <input type="hidden" name={`channel_${i}`} value={channels[i] ?? ""} />
          <input type="hidden" name={`platform_${i}`} value={platforms[i] ?? "twitch"} />
          <input type="hidden" name={`mode_${i}`} value={modes[i] ?? "watch"} />
        </div>
      ))}
      <p className="text-sm text-ink-400">
        {t("sourceIntro")}
        {maxSlots > 1 ? t("sourceIntroMulti", { max: maxSlots }) : t("sourceIntroSingle")}
      </p>
      <LiveSlotTabs
        count={slotCount}
        maxSlots={maxSlots}
        active={index}
        onSelect={(next) => {
          setActive(next);
          onActiveSlotChange?.(next);
        }}
        onAdd={maxSlots > 1 ? addSlot : undefined}
        onRemove={maxSlots > 1 ? (slotIndex) => void removeSlot(slotIndex) : undefined}
      />
      <fieldset className="space-y-3 rounded-2xl border border-white/10 p-4">
        <legend className="px-1 text-sm font-medium text-white">
          {maxSlots > 1 ? t("liveN", { n: index + 1 }) : t("thisLive")}
        </legend>
        <label className="block text-sm font-medium text-ink-200">
          {t("urlLabel")}
          <input
            value={channels[index] ?? ""}
            onChange={(event) => onChannelChange(index, event.target.value)}
            placeholder={PLATFORM_PLACEHOLDERS[platform]}
            autoComplete="off"
            spellCheck={false}
            required
            disabled={saving}
            className={inputClass}
          />
        </label>
        <label className="block text-sm font-medium text-ink-200">
          {t("platformLabel")}
          <select
            value={platform}
            onChange={(event) => {
              const value = event.target.value as IngestPlatform;
              setPlatforms((current) =>
                current.map((item, i) => (i === index ? value : item)),
              );
            }}
            disabled={fromUrl}
            className={cx(selectClass, fromUrl && "opacity-80")}
          >
            {PLATFORM_OPTIONS.map((option) => (
              <option key={option.id} value={option.id}>
                {option.label}
              </option>
            ))}
          </select>
          {fromUrl ? (
            <span className="mt-1.5 block text-xs text-ink-400">
              {t("platformDetected", { platform: PLATFORM_LABELS[platform] })}
            </span>
          ) : (
            <span className="mt-1.5 block text-xs text-ink-400">{t("platformManual")}</span>
          )}
        </label>
        <label className="block text-sm font-medium text-ink-200">
          {t("videoSource")}
          <select
            value={modes[index] || "watch"}
            onChange={(event) => {
              const value = event.target.value === "rtmp" ? "rtmp" : "watch";
              setModes((current) => current.map((item, i) => (i === index ? value : item)));
            }}
            className={selectClass}
          >
            <option value="watch">{t("watchMode")}</option>
            <option value="rtmp">{t("rtmpMode")}</option>
          </select>
        </label>
      </fieldset>
      <button
        type="submit"
        disabled={saving}
        className={buttonClasses({ variant: "secondary" })}
      >
        {saving ? t("verifying") : t("save")}
      </button>
    </form>
  );
}

/** Create / rotate / revoke — one RTMP URL + stream key for OBS. */
export function StreamKeyManager({
  canManage,
  ingestOnline,
  rtmpUrl,
  existingKey,
  timeZone,
  defaultLabel,
  onIssued,
  compact = false,
  showSource = false,
  source,
}: {
  canManage: boolean;
  ingestOnline: boolean;
  rtmpUrl: string | null;
  existingKey: StreamKey | null;
  timeZone?: string;
  defaultLabel?: string;
  onIssued?: (key: StreamKey) => void;
  /** Shorter copy for onboarding. */
  compact?: boolean;
  /** Settings and live page: one channel per simultaneous live. */
  showSource?: boolean;
  source?: IngestSource;
}) {
  const t = useTranslations("ingest");
  const locale = useLocale() as Locale;
  const [freshKey, setFreshKey] = useState<StreamKey | null>(null);
  const activeMeta = freshKey ?? existingKey;
  const clearSecret = freshKey?.stream_key ?? null;
  const serverUrl = freshKey?.rtmps_url ?? existingKey?.rtmps_url ?? rtmpUrl;

  function handleIssued(key: StreamKey) {
    setFreshKey(key);
    onIssued?.(key);
  }

  return (
    <div className="space-y-4">
      {!compact ? (
        <Notice tone="neutral" title={t("obsNoticeTitle")}>
          {t("obsNoticeBody")}
          {source && source.max_slots > 1 ? t("obsNoticeMulti") : ""}
        </Notice>
      ) : null}

      {!ingestOnline ? (
        <Notice tone="warn" title={t("serverOfflineTitle")}>
          {t("serverOfflineBody")}
        </Notice>
      ) : null}

      {serverUrl ? (
        <div className="rounded-2xl border border-white/10 bg-ink-950/70 p-4">
          <CopyField label={t("obsServerLabel")} value={serverUrl} />
          <p className="mt-2 text-xs text-ink-400">{t("obsServerHint")}</p>
        </div>
      ) : null}

      {activeMeta || clearSecret ? (
        <div className="space-y-3 rounded-2xl border border-white/10 bg-ink-950/70 p-4">
          <p className="text-sm font-medium text-white">
            {compact ? t("yourKey") : t("activeKey")}
            {!compact && activeMeta?.label ? (
              <span className="ml-2 font-normal text-ink-400">· {activeMeta.label}</span>
            ) : null}
          </p>
          {clearSecret ? (
            <>
              <Notice tone="warn" title={t("copyKeyNowTitle")}>
                {t("copyKeyNowBody")}
              </Notice>
              {serverUrl ? <CopyField label={t("server")} value={serverUrl} /> : null}
              <CopyField label={t("secretKey")} value={clearSecret} />
            </>
          ) : (
            <p className="text-sm leading-relaxed text-ink-400">
              {compact
                ? t("secretHiddenCompact")
                : timeZone && activeMeta
                  ? t("secretMetaCreated", {
                      created: formatDateTime(activeMeta.created_at, timeZone, locale),
                      lastUsed: activeMeta.last_used_at
                        ? t("secretMetaLastUsed", {
                            at: formatDateTime(activeMeta.last_used_at, timeZone, locale),
                          })
                        : "",
                    }) + t("secretHidden")
                  : t("secretHidden")}
            </p>
          )}
        </div>
      ) : null}

      {canManage ? (
        !existingKey && !freshKey ? (
          <IssueOrRotateForm
            action={issueIngestKeyAction}
            submitLabel={t("createKey")}
            pendingLabel={t("creatingKey")}
            defaultLabel={defaultLabel}
            onIssued={handleIssued}
          />
        ) : (
          <div className="space-y-4">
            <IssueOrRotateForm
              action={rotateIngestKeyAction}
              submitLabel={compact ? t("regenerateShow") : t("regenerateKey")}
              pendingLabel={t("regeneratingKey")}
              defaultLabel={activeMeta?.label || defaultLabel}
              onIssued={handleIssued}
            />
            {!compact ? (
              <Form
                action={revokeIngestKeyAction as (state: FormState) => Promise<FormState>}
                className="space-y-2"
              >
                <SubmitButton variant="danger" pendingLabel={t("revokingKey")}>
                  {t("revokeKey")}
                </SubmitButton>
              </Form>
            ) : null}
          </div>
        )
      ) : (
        <p className="text-sm text-ink-400">{t("adminOnly")}</p>
      )}

      {showSource && canManage && source ? <IngestSourceForm source={source} /> : null}
    </div>
  );
}
