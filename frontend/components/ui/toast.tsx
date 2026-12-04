"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import { cx } from "@/lib/format";

export type ToastTone = "success" | "error" | "info";

type ToastRecord = {
  id: number;
  message: string;
  tone: ToastTone;
};

type ToastState = { status: string; message?: string; fields?: Record<string, string> };

const TONES: Record<ToastTone, string> = {
  success:
    "bg-gradient-to-b from-brand-400 to-brand-500 text-white shadow-[0_10px_28px_-10px_rgba(0,19,222,0.75)]",
  error:
    "border border-danger-500/50 bg-danger-500/10 text-danger-400 shadow-[0_8px_24px_-16px_rgba(0,0,0,0.8)]",
  info: "border border-white/12 bg-white/[0.04] text-white shadow-[0_8px_24px_-16px_rgba(0,0,0,0.8)]",
};

let nextId = 1;
const empty: ToastRecord[] = [];
let items: ToastRecord[] = empty;
const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

function dismiss(id: number) {
  const next = items.filter((item) => item.id !== id);
  if (next.length === items.length) return;
  items = next.length === 0 ? empty : next;
  emit();
}

export function toast(message: string, tone: ToastTone = "info") {
  const text = message.trim();
  if (!text) return;
  if (items.some((item) => item.message === text && item.tone === tone)) return;
  const id = nextId++;
  items = [...items, { id, message: text, tone }];
  emit();
  const ttl = tone === "error" ? 7000 : 4500;
  window.setTimeout(() => dismiss(id), ttl);
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function snapshot() {
  return items;
}

/** Show the outcome of a server action once, without an inline banner. */
export function useActionToast(state: ToastState) {
  useEffect(() => {
    const tone: ToastTone | null =
      state.status === "error" ? "error" : state.status === "success" ? "success" : null;
    if (!tone) return;
    const message =
      state.message ||
      (tone === "error" ? Object.values(state.fields ?? {}).filter(Boolean).join(" ") : "");
    if (!message) return;
    const timer = window.setTimeout(() => toast(message, tone), 0);
    return () => window.clearTimeout(timer);
  }, [state]);
}

/** One-shot message from a server render (return URL, session reason). */
export function ToastOnMount({ message, tone }: { message: string; tone: ToastTone }) {
  useEffect(() => {
    const timer = window.setTimeout(() => toast(message, tone), 0);
    return () => window.clearTimeout(timer);
  }, [message, tone]);
  return null;
}

export function Toaster() {
  const t = useTranslations("common");
  const [current, setCurrent] = useState<ToastRecord[]>(empty);
  useEffect(() => subscribe(() => setCurrent(snapshot())), []);
  if (current.length === 0) return null;
  return (
    <div
      aria-live="polite"
      aria-relevant="additions"
      className="pointer-events-none fixed right-4 bottom-4 z-[100] flex w-[min(100%-2rem,24rem)] flex-col-reverse gap-2 sm:right-6 sm:bottom-6"
    >
      {current.map((item) => (
        <div
          key={item.id}
          role={item.tone === "error" ? "alert" : "status"}
          className={cx(
            "pointer-events-auto flex items-center gap-3 rounded-xl px-4 py-2.5 text-sm font-medium",
            "animate-fade-up",
            TONES[item.tone],
          )}
        >
          <p className="min-w-0 flex-1 leading-snug">{item.message}</p>
          <button
            type="button"
            onClick={() => dismiss(item.id)}
            aria-label={t("toastClose")}
            className={cx(
              "inline-flex size-7 shrink-0 items-center justify-center rounded-lg text-base leading-none",
              "transition-colors hover:bg-white/10",
            )}
          >
            ×
          </button>
        </div>
      ))}
    </div>
  );
}
