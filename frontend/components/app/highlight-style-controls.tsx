"use client";

import { useMemo, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import type { HighlightStyle } from "@/types/api";
import { buttonClasses } from "@/components/ui/button";
import { DEFAULT_HIGHLIGHT_STYLE } from "@/lib/highlight-style";
import { cx } from "@/lib/format";

type Props = {
  value: HighlightStyle;
  onChange: (next: HighlightStyle) => void;
  /** Persist current style as the default for future highlights. */
  onSaveAsDefault?: () => void;
  className?: string;
};

const FONT_VALUES: HighlightStyle["font"][] = [
  "komika",
  "impact",
  "montserrat",
  "bebas",
  "system",
];

const ANIM_VALUES: HighlightStyle["caption_animation"][] = ["none", "scale", "bounce", "fade"];

const POSITION_VALUES: HighlightStyle["caption_position"][] = ["top", "center", "bottom"];

function FieldLabel({ children }: { children: ReactNode }) {
  return <span className="mb-1.5 block text-xs font-medium text-ink-300">{children}</span>;
}

function selectClassName() {
  return "w-full rounded-lg border border-ink-600 bg-ink-900 px-3 py-2 text-sm text-ink-100 hover:border-ink-500";
}

function Range({
  label,
  value,
  min,
  max,
  step,
  onChange,
  suffix = "",
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  onChange: (n: number) => void;
  suffix?: string;
}) {
  return (
    <label className="block">
      <FieldLabel>
        {label} · {value}
        {suffix}
      </FieldLabel>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className="w-full accent-brand-500"
      />
    </label>
  );
}

export function HighlightStyleControls({
  value,
  onChange,
  onSaveAsDefault,
  className,
}: Props) {
  const t = useTranslations("highlightsUi");
  const fontOptions = useMemo(
    () =>
      FONT_VALUES.map((font) => ({
        value: font,
        label:
          font === "system"
            ? t("fontSystem")
            : font.charAt(0).toUpperCase() + font.slice(1),
      })),
    [t],
  );
  const animOptions = useMemo(
    () =>
      ANIM_VALUES.map((anim) => ({
        value: anim,
        label: anim === "none" ? t("animNone") : anim.charAt(0).toUpperCase() + anim.slice(1),
      })),
    [t],
  );
  const positionOptions = useMemo(
    () =>
      POSITION_VALUES.map((pos) => ({
        value: pos,
        label:
          pos === "top" ? t("posTop") : pos === "center" ? t("posCenter") : t("posBottom"),
      })),
    [t],
  );

  function patch(partial: Partial<HighlightStyle>) {
    onChange({ ...value, ...partial });
  }

  return (
    <div className={cx("space-y-5", className)}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-medium text-white">{t("customization")}</p>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            className="text-xs text-brand-300 hover:text-brand-200"
            onClick={() => onChange(DEFAULT_HIGHLIGHT_STYLE)}
          >
            {t("reset")}
          </button>
          {onSaveAsDefault ? (
            <button
              type="button"
              className={buttonClasses({ variant: "secondary", size: "sm" })}
              onClick={onSaveAsDefault}
            >
              {t("saveAsDefault")}
            </button>
          ) : null}
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <label className="block">
          <FieldLabel>{t("captionFont")}</FieldLabel>
          <select
            className={selectClassName()}
            value={value.font}
            onChange={(e) => patch({ font: e.target.value as HighlightStyle["font"] })}
          >
            {fontOptions.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </label>

        <label className="block">
          <FieldLabel>{t("activeWordAnim")}</FieldLabel>
          <select
            className={selectClassName()}
            value={value.caption_animation}
            onChange={(e) =>
              patch({
                caption_animation: e.target.value as HighlightStyle["caption_animation"],
              })
            }
          >
            {animOptions.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </label>

        <label className="block">
          <FieldLabel>{t("captionPosition")}</FieldLabel>
          <select
            className={selectClassName()}
            value={value.caption_position}
            onChange={(e) =>
              patch({
                caption_position: e.target.value as HighlightStyle["caption_position"],
              })
            }
          >
            {positionOptions.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </label>

        <label className="block">
          <FieldLabel>{t("gameplayFit")}</FieldLabel>
          <select
            className={selectClassName()}
            value={value.gameplay_fit}
            onChange={(e) =>
              patch({ gameplay_fit: e.target.value as HighlightStyle["gameplay_fit"] })
            }
          >
            <option value="height">{t("fitHeight")}</option>
            <option value="width">{t("fitWidth")}</option>
          </select>
        </label>

        <label className="block">
          <FieldLabel>{t("captionColor")}</FieldLabel>
          <input
            type="color"
            value={value.caption_color}
            onChange={(e) => patch({ caption_color: e.target.value })}
            className="h-10 w-full cursor-pointer rounded-lg border border-ink-600 bg-ink-900 p-1"
          />
        </label>

        <label className="block">
          <FieldLabel>{t("highlightColor")}</FieldLabel>
          <input
            type="color"
            value={value.highlight_color}
            onChange={(e) => patch({ highlight_color: e.target.value })}
            className="h-10 w-full cursor-pointer rounded-lg border border-ink-600 bg-ink-900 p-1"
          />
        </label>
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <Range
          label={t("gameplayScale")}
          value={Number(value.gameplay_scale.toFixed(2))}
          min={0.6}
          max={1.8}
          step={0.05}
          onChange={(n) => patch({ gameplay_scale: n })}
        />
        <Range
          label={t("cameraScale")}
          value={Number(value.camera_scale.toFixed(2))}
          min={0.6}
          max={1.8}
          step={0.05}
          onChange={(n) => patch({ camera_scale: n })}
        />
        <Range
          label={t("gameplayX")}
          value={value.gameplay_offset_x}
          min={-40}
          max={40}
          step={1}
          suffix="%"
          onChange={(n) => patch({ gameplay_offset_x: n })}
        />
        <Range
          label={t("gameplayY")}
          value={value.gameplay_offset_y}
          min={-40}
          max={40}
          step={1}
          suffix="%"
          onChange={(n) => patch({ gameplay_offset_y: n })}
        />
        <Range
          label={t("cameraX")}
          value={value.camera_offset_x}
          min={-40}
          max={40}
          step={1}
          suffix="%"
          onChange={(n) => patch({ camera_offset_x: n })}
        />
        <Range
          label={t("cameraY")}
          value={value.camera_offset_y}
          min={-40}
          max={40}
          step={1}
          suffix="%"
          onChange={(n) => patch({ camera_offset_y: n })}
        />
      </div>
    </div>
  );
}
