"use client";

import type { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { cx } from "@/lib/format";

/** Tab strip for multi-live dashboards — Live 1…N plus optional +. */
export function LiveSlotTabs({
  count,
  maxSlots,
  active,
  onSelect,
  onAdd,
  onRemove,
  labels,
}: {
  count: number;
  maxSlots: number;
  active: number;
  onSelect: (index: number) => void;
  onAdd?: () => void;
  /** Drop one tab. Shown only when more than one live is open. */
  onRemove?: (index: number) => void;
  labels?: string[];
}) {
  const t = useTranslations("liveUi");
  const canAdd = Boolean(onAdd) && count < maxSlots && maxSlots > 1;
  const canRemove = Boolean(onRemove) && count > 1;
  if (count <= 1 && !canAdd) return null;

  return (
    <div className="flex flex-wrap items-center gap-2" role="tablist" aria-label={t("slotTabsAria")}>
      {Array.from({ length: count }, (_, index) => {
        const selected = index === active;
        const label = labels?.[index] || t("liveTab", { n: index + 1 });
        return (
          <span key={index} className="inline-flex items-center">
            <button
              type="button"
              role="tab"
              aria-selected={selected}
              onClick={() => onSelect(index)}
              className={cx(
                "px-3.5 py-2 text-sm font-medium transition-colors",
                canRemove ? "rounded-l-xl pr-1.5" : "rounded-xl",
                selected
                  ? "bg-brand-500/25 text-brand-100 ring-1 ring-brand-400/50"
                  : "bg-ink-950/60 text-ink-300 ring-1 ring-white/10 hover:bg-ink-900 hover:text-ink-100",
              )}
            >
              {label}
            </button>
            {canRemove ? (
              <button
                type="button"
                aria-label={t("removeLive", { n: index + 1 })}
                title={t("removeLive", { n: index + 1 })}
                onClick={() => onRemove?.(index)}
                className={cx(
                  "rounded-r-xl px-2 py-2 text-sm font-medium transition-colors",
                  selected
                    ? "bg-brand-500/25 text-brand-100 ring-1 ring-brand-400/50 hover:text-white"
                    : "bg-ink-950/60 text-ink-400 ring-1 ring-white/10 hover:bg-ink-900 hover:text-ink-100",
                )}
              >
                ×
              </button>
            ) : null}
          </span>
        );
      })}
      {canAdd ? (
        <button
          type="button"
          onClick={onAdd}
          aria-label={t("addLive", { current: count, max: maxSlots })}
          title={t("addLive", { current: count, max: maxSlots })}
          className="inline-flex size-10 items-center justify-center rounded-xl bg-ink-950/60 text-lg font-semibold text-brand-300 ring-1 ring-white/10 hover:bg-brand-500/15 hover:text-brand-200"
        >
          +
        </button>
      ) : null}
    </div>
  );
}

export function LiveSlotPanel({ children }: { children: ReactNode }) {
  return <div role="tabpanel">{children}</div>;
}
