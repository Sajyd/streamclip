"use client";

import { useTranslations } from "next-intl";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { saveIngestSourceAction, saveSlotAutoPublishAction } from "@/app/actions/ingest";
import { LiveSlotPanel, LiveSlotTabs } from "@/components/app/live-slot-tabs";
import { buttonClasses } from "@/components/ui/button";
import { toast } from "@/components/ui/toast";
import { idleState } from "@/lib/form-state";
import { cx } from "@/lib/format";
import {
  detectPlatformFromInput,
  parseLiveInput,
  PLATFORM_LABELS,
  PLATFORM_PLACEHOLDERS,
} from "@/lib/stream-source";
import type { IngestSource } from "@/types/api";

function slotUrl(slot: IngestSource["slots"][number] | undefined): string {
  if (!slot) return "";
  return (slot.stream_url || slot.channel || "").trim();
}

function externalHref(url: string): string | null {
  const text = url.trim();
  if (!text) return null;
  if (/^https?:\/\//i.test(text)) return text;
  const detected = detectPlatformFromInput(text);
  if (detected || /^[\w.-]+\.[a-z]{2,}\//i.test(text)) {
    return `https://${text.replace(/^\/+/, "")}`;
  }
  return null;
}

const PUBLISH_TARGETS = [
  { id: "youtube", label: "YouTube" },
  { id: "tiktok", label: "TikTok" },
  { id: "instagram", label: "Instagram" },
] as const;

function emptySlot(): IngestSource["slots"][number] {
  return {
    mode: "watch",
    platform: "twitch",
    channel: "",
    stream_url: "",
    channel_error: "",
    chat_error: "",
    auto_publish: [],
  };
}

/** Home control: tabbed lives — paste URL → Valider, + to add up to plan max. */
export function DashboardLiveUrl({
  source,
  activeSlot = 0,
  onActiveSlotChange,
  autoPublish = null,
}: {
  source: IngestSource;
  activeSlot?: number;
  onActiveSlotChange?: (index: number) => void;
  autoPublish?: { available: boolean; connected: string[] } | null;
}) {
  const router = useRouter();
  const t = useTranslations("live");
  const tc = useTranslations("common");
  const inputRef = useRef<HTMLInputElement | null>(null);
  const maxSlots = Math.max(1, source.max_slots || source.slot_count || 1);
  const [slots, setSlots] = useState(() =>
    source.slots.length ? source.slots.map((slot) => ({ ...slot })) : [emptySlot()],
  );
  const [values, setValues] = useState(() => slots.map((slot) => slotUrl(slot)));
  const [editing, setEditing] = useState(() => slots.map((slot) => !slotUrl(slot)));
  const [active, setActive] = useState(() =>
    Math.min(Math.max(0, activeSlot), Math.max(0, slots.length - 1)),
  );
  const [saving, setSaving] = useState(false);
  const multi = maxSlots > 1;

  const sourceKey = JSON.stringify([maxSlots, source.slots.map((slot) =>
    [slot.mode, slot.platform, slotUrl(slot), slot.auto_publish],
  )]);
  const [savedSource, setSavedSource] = useState(sourceKey);
  if (savedSource !== sourceKey) {
    setSavedSource(sourceKey);
    const next = source.slots.length ? source.slots.map((slot) => ({ ...slot })) : [emptySlot()];
    setSlots(next);
    setValues(next.map((slot) => slotUrl(slot)));
    setEditing(next.map((slot) => !slotUrl(slot)));
    setActive((current) => Math.min(current, Math.max(0, next.length - 1)));
  }

  useEffect(() => {
    onActiveSlotChange?.(active);
  }, [active, onActiveSlotChange]);

  useEffect(() => {
    if (editing[active]) inputRef.current?.focus();
  }, [active, editing]);

  function selectSlot(index: number) {
    setActive(index);
    onActiveSlotChange?.(index);
  }

  function addSlot() {
    if (slots.length >= maxSlots) return;
    setSlots((current) => [...current, emptySlot()]);
    setValues((current) => [...current, ""]);
    setEditing((current) => [...current, true]);
    const next = slots.length;
    setActive(next);
    onActiveSlotChange?.(next);
  }

  async function removeSlot(index: number) {
    if (!multi || slots.length <= 1 || saving) return;
    const removed = slots[index];
    const nextSlots = slots.filter((_, i) => i !== index);
    const nextValues = values.filter((_, i) => i !== index);
    const nextEditing = editing.filter((_, i) => i !== index);
    const nextActive = Math.min(index, nextSlots.length - 1);
    setSlots(nextSlots);
    setValues(nextValues);
    setEditing(nextEditing);
    setActive(nextActive);
    onActiveSlotChange?.(nextActive);
    if (!slotUrl(removed)) return;

    const kept = nextSlots
      .map((slot, slotIndex) => ({ slot, value: (nextValues[slotIndex] ?? "").trim() }))
      .filter((item) => item.value.length >= 2);
    if (!kept.length) {
      setSlots(slots);
      setValues(values);
      setEditing(editing);
      setActive(index);
      onActiveSlotChange?.(index);
      toast(t("pasteUrlError"), "error");
      return;
    }

    const data = new FormData();
    data.set("slot_count", String(kept.length));
    kept.forEach((item, slotIndex) => {
      const parsed = parseLiveInput(item.value, item.slot.platform ?? "twitch");
      data.set(`mode_${slotIndex}`, item.slot.mode || "watch");
      data.set(`platform_${slotIndex}`, parsed?.platform ?? item.slot.platform ?? "twitch");
      data.set(`channel_${slotIndex}`, item.value);
      if (!slotUrl(item.slot) && autoPublish?.available) {
        data.set(`auto_publish_${slotIndex}`, (item.slot.auto_publish ?? []).join(","));
      }
    });
    setSaving(true);
    try {
      const result = await saveIngestSourceAction(idleState, data);
      if (result.status === "error") {
        toast(result.message ?? t("liveNotFound"), "error");
        setSlots(slots);
        setValues(values);
        setEditing(editing);
        setActive(index);
        onActiveSlotChange?.(index);
        return;
      }
      void confirmWatch(result.message);
    } finally {
      setSaving(false);
    }
  }

  async function submit() {
    const trimmed = values.map((value) => value.trim());
    for (let index = 0; index < slots.length; index += 1) {
      if (trimmed[index]!.length < 2) {
        toast(
          multi ? t("pasteUrlErrorSlot", { slot: index + 1 }) : t("pasteUrlError"),
          "error",
        );
        setActive(index);
        setEditing((current) => current.map((_, i) => i === index || current[i]!));
        return;
      }
    }

    const parsedSlots = trimmed.map((value, index) => {
      const fallback = slots[index]?.platform ?? "twitch";
      return parseLiveInput(value, fallback);
    });
    const invalid = parsedSlots.findIndex((parsed) => !parsed);
    if (invalid >= 0) {
      toast(
        multi ? t("invalidUrlSlot", { slot: invalid + 1 }) : t("invalidUrl"),
        "error",
      );
      setActive(invalid);
      return;
    }

    const data = new FormData();
    data.set("slot_count", String(slots.length));
    parsedSlots.forEach((parsed, index) => {
      const slot = slots[index];
      data.set(`mode_${index}`, slot?.mode || "watch");
      data.set(`platform_${index}`, parsed!.platform);
      data.set(`channel_${index}`, trimmed[index]!);
      if (!slotUrl(slot) && autoPublish?.available) {
        data.set(`auto_publish_${index}`, (slot?.auto_publish ?? []).join(","));
      }
    });

    const nextSlots = parsedSlots.map((parsed, slotIndex) => ({
      mode: slots[slotIndex]?.mode ?? ("watch" as const),
      platform: parsed!.platform,
      channel: parsed!.channel,
      stream_url: trimmed[slotIndex]!,
      channel_error: "",
      chat_error: "",
      auto_publish: slots[slotIndex]?.auto_publish ?? [],
    }));

    setSaving(true);
    try {
      const result = await saveIngestSourceAction(idleState, data);
      if (result.status === "error") {
        toast(result.message ?? t("liveNotFound"), "error");
        return;
      }
      // The saved URL must show immediately. Waiting for router.refresh() left
      // the previous URL on screen, and kept "Vérification…" up on a new live.
      setSlots(nextSlots);
      setValues(nextSlots.map((slot) => slotUrl(slot)));
      setEditing(nextSlots.map(() => false));
      void confirmWatch(result.message);
    } finally {
      setSaving(false);
    }
  }

  async function confirmWatch(fallback?: string) {
    try {
      const response = await fetch("/api/live/watch-sync", {
        method: "POST",
        cache: "no-store",
        credentials: "same-origin",
      });
      const payload = (await response.json().catch(() => null)) as {
        live?: boolean | null;
        message?: string;
      } | null;
      if (payload?.live === true) {
        toast(payload.message || t("liveDetected"), "success");
      } else if (payload?.live === false) {
        toast(payload.message || t("urlSavedNoLive"), "success");
      } else {
        toast(fallback ?? t("liveSaved"), "success");
      }
    } catch {
      toast(fallback ?? t("liveSaved"), "success");
    }
    router.refresh();
  }

  const index = Math.min(active, Math.max(0, slots.length - 1));
  const slot = slots[index] ?? emptySlot();
  const savedUrl = slotUrl(slot);
  const value = values[index] ?? "";
  const isEditing = editing[index] ?? !savedUrl;
  const href = externalHref(savedUrl);
  const platform =
    detectPlatformFromInput(isEditing ? value : savedUrl) ?? slot.platform ?? null;

  return (
    <div className="space-y-3">
      <LiveSlotTabs
        count={slots.length}
        maxSlots={maxSlots}
        active={index}
        onSelect={selectSlot}
        onAdd={multi ? addSlot : undefined}
        onRemove={multi ? (slotIndex) => void removeSlot(slotIndex) : undefined}
      />

      <LiveSlotPanel>
        {!isEditing && savedUrl ? (
          <div className="flex flex-wrap items-center gap-3 rounded-2xl border border-white/10 bg-ink-950/60 px-4 py-3 sm:px-5">
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2.5">
              {platform ? (
                <span className="shrink-0 rounded-lg bg-white/5 px-2 py-1 text-xs font-medium text-ink-300">
                  {PLATFORM_LABELS[platform]}
                </span>
              ) : null}
              {href ? (
                <a
                  href={href}
                  target="_blank"
                  rel="noreferrer"
                  className="min-w-0 flex-1 truncate text-2xl font-semibold tracking-tight text-brand-300 hover:text-brand-200 hover:underline"
                  title={savedUrl}
                >
                  {savedUrl}
                </a>
              ) : (
                <span
                  className="min-w-0 flex-1 truncate text-2xl font-semibold tracking-tight text-white"
                  title={savedUrl}
                >
                  {savedUrl}
                </span>
              )}
            </div>
            {autoPublish ? (
              <LiveAutoPublish
                slotIndex={index}
                selected={slot.auto_publish ?? []}
                available={autoPublish.available}
                connected={autoPublish.connected}
                onSaved={(platforms) => {
                  setSlots((current) =>
                    current.map((item, slotIndex) =>
                      slotIndex === index ? { ...item, auto_publish: platforms } : item,
                    ),
                  );
                }}
              />
            ) : null}
            <button
              type="button"
              className={buttonClasses({ variant: "secondary", size: "sm" })}
              onClick={() => {
                setValues((current) =>
                  current.map((item, i) => (i === index ? savedUrl : item)),
                );
                setEditing((current) => current.map((item, i) => (i === index ? true : item)));
              }}
            >
              {t("edit")}
            </button>
          </div>
        ) : (
          <form
            className="rounded-2xl border border-white/10 bg-ink-950/60 px-4 py-3 sm:px-5"
            onSubmit={(event) => {
              event.preventDefault();
              submit();
            }}
          >
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <input
                ref={inputRef}
                value={value}
                onChange={(event) => {
                  const next = event.target.value;
                  setValues((current) => current.map((item, i) => (i === index ? next : item)));
                }}
                placeholder={PLATFORM_PLACEHOLDERS.twitch}
                autoComplete="off"
                spellCheck={false}
                disabled={saving}
                aria-label={multi ? t("urlEyebrowSlot", { slot: index + 1 }) : t("urlEyebrow")}
                className={cx(
                  "h-12 min-w-0 flex-1 rounded-xl border border-ink-600 bg-ink-950 px-3 text-2xl font-semibold tracking-tight text-ink-100",
                  "placeholder:text-base placeholder:font-normal placeholder:tracking-normal placeholder:text-ink-500",
                  "focus:border-brand-400 focus:outline-none",
                )}
              />
              {autoPublish ? (
                <LiveAutoPublish
                  slotIndex={index}
                  unsaved={!savedUrl}
                  selected={slot.auto_publish ?? []}
                  available={autoPublish.available}
                  connected={autoPublish.connected}
                  onSaved={(platforms) => {
                    setSlots((current) =>
                      current.map((item, slotIndex) =>
                        slotIndex === index ? { ...item, auto_publish: platforms } : item,
                      ),
                    );
                  }}
                />
              ) : null}
              <div className="flex shrink-0 gap-2">
                {savedUrl ? (
                  <button
                    type="button"
                    className={buttonClasses({ variant: "ghost", size: "md" })}
                    disabled={saving}
                    onClick={() => {
                      setValues((current) =>
                        current.map((item, i) => (i === index ? savedUrl : item)),
                      );
                      setEditing((current) =>
                        current.map((item, i) => (i === index ? false : item)),
                      );
                    }}
                  >
                    {tc("cancel")}
                  </button>
                ) : null}
                <button
                  type="submit"
                  className={buttonClasses({ variant: "primary", size: "md" })}
                  disabled={saving}
                >
                  {saving ? t("verifying") : t("validate")}
                </button>
              </div>
            </div>
          </form>
        )}
      </LiveSlotPanel>
    </div>
  );
}

function LiveAutoPublish({
  slotIndex,
  unsaved = false,
  selected,
  available,
  connected,
  onSaved,
}: {
  slotIndex: number;
  unsaved?: boolean;
  selected: string[];
  available: boolean;
  connected: string[];
  onSaved: (platforms: string[]) => void;
}) {
  const t = useTranslations("live");
  const rootRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!open) return;
    function onPointer(event: MouseEvent) {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    }
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const summary = PUBLISH_TARGETS
    .filter((item) => available && connected.includes(item.id) && selected.includes(item.id))
    .map((item) => item.id === "tiktok" ? t("tiktokReview") : item.label)
    .join(", ") || t("autoPublishOff");

  async function toggle(id: string) {
    if (!connected.includes(id) || saving) return;
    const next = selected.includes(id) ? selected.filter((item) => item !== id) : [...selected, id];
    // A new live has no server-side index until its URL is saved.
    if (unsaved) {
      onSaved(next);
      return;
    }
    setSaving(true);
    try {
      const result = await saveSlotAutoPublishAction(slotIndex, next);
      if (result.status === "error") {
        toast(result.message ?? t("liveNotFound"), "error");
        return;
      }
      onSaved(next);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div ref={rootRef} className="relative shrink-0">
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={saving}
        onClick={() => setOpen((current) => !current)}
        className={buttonClasses({ variant: "secondary", size: "sm", className: "max-w-56" })}
      >
        <span className="truncate">
          {t("autoPublishMenu")}
          <span className="text-ink-300"> · {summary}</span>
        </span>
      </button>
      {open ? (
        <div
          role="menu"
          aria-label={t("autoPublishMenu")}
          className="absolute left-0 z-30 mt-2 w-64 rounded-xl border border-white/10 bg-ink-950 p-1.5 shadow-xl sm:left-auto sm:right-0"
        >
          {!available ? (
            <div className="space-y-2 px-2.5 py-2 text-sm text-ink-300">
              <p>{t("autoPublishPaid")}</p>
              <a href="/billing" className="inline-block text-brand-300 hover:text-brand-200">
                {t("autoPublishPlans")}
              </a>
            </div>
          ) : (
            PUBLISH_TARGETS.map((item) => {
              const linked = connected.includes(item.id);
              const checked = selected.includes(item.id);
              if (!linked) {
                return (
                  <div
                    key={item.id}
                    className="flex items-center justify-between gap-3 rounded-lg px-2.5 py-2 text-sm text-ink-400"
                  >
                    <span>{item.label}</span>
                    <a href={`/settings#social-${item.id}`} className="text-brand-300 hover:text-brand-200">
                      {t("autoPublishConnect")}
                    </a>
                  </div>
                );
              }
              return (
                <button
                  key={item.id}
                  type="button"
                  role="menuitemcheckbox"
                  aria-checked={checked}
                  disabled={saving}
                  onClick={() => void toggle(item.id)}
                  className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm text-white hover:bg-white/5"
                >
                  <span
                    className={cx(
                      "flex size-4 shrink-0 items-center justify-center rounded border text-[10px]",
                      checked
                        ? "border-brand-400 bg-brand-500 text-white"
                        : "border-white/25 text-transparent",
                    )}
                    aria-hidden
                  >
                    ✓
                  </span>
                  {item.id === "tiktok" ? t("tiktokReview") : item.label}
                </button>
              );
            })
          )}
        </div>
      ) : null}
    </div>
  );
}
