"use client";

import type { ReactNode } from "react";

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

const FONT_OPTIONS: Array<{ value: HighlightStyle["font"]; label: string }> = [
  { value: "komika", label: "Komika" },
  { value: "impact", label: "Impact" },
  { value: "montserrat", label: "Montserrat" },
  { value: "bebas", label: "Bebas" },
  { value: "system", label: "Système" },
];

const ANIM_OPTIONS: Array<{ value: HighlightStyle["caption_animation"]; label: string }> = [
  { value: "none", label: "Aucune" },
  { value: "scale", label: "Scale" },
  { value: "bounce", label: "Bounce" },
  { value: "fade", label: "Fade" },
];

const POSITION_OPTIONS: Array<{ value: HighlightStyle["caption_position"]; label: string }> = [
  { value: "top", label: "Haut" },
  { value: "center", label: "Centre" },
  { value: "bottom", label: "Bas" },
];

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
  function patch(partial: Partial<HighlightStyle>) {
    onChange({ ...value, ...partial });
  }

  return (
    <div className={cx("space-y-5", className)}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-medium text-white">Personnalisation</p>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            className="text-xs text-brand-300 hover:text-brand-200"
            onClick={() => onChange(DEFAULT_HIGHLIGHT_STYLE)}
          >
            Réinitialiser
          </button>
          {onSaveAsDefault ? (
            <button
              type="button"
              className={buttonClasses({ variant: "secondary", size: "sm" })}
              onClick={onSaveAsDefault}
            >
              Enregistrer comme défaut
            </button>
          ) : null}
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <label className="block">
          <FieldLabel>Police des sous-titres</FieldLabel>
          <select
            className={selectClassName()}
            value={value.font}
            onChange={(e) => patch({ font: e.target.value as HighlightStyle["font"] })}
          >
            {FONT_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </label>

        <label className="block">
          <FieldLabel>Animation du mot actif</FieldLabel>
          <select
            className={selectClassName()}
            value={value.caption_animation}
            onChange={(e) =>
              patch({
                caption_animation: e.target.value as HighlightStyle["caption_animation"],
              })
            }
          >
            {ANIM_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </label>

        <label className="block">
          <FieldLabel>Position des sous-titres</FieldLabel>
          <select
            className={selectClassName()}
            value={value.caption_position}
            onChange={(e) =>
              patch({
                caption_position: e.target.value as HighlightStyle["caption_position"],
              })
            }
          >
            {POSITION_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </label>

        <label className="block">
          <FieldLabel>Cadrage gameplay</FieldLabel>
          <select
            className={selectClassName()}
            value={value.gameplay_fit}
            onChange={(e) =>
              patch({ gameplay_fit: e.target.value as HighlightStyle["gameplay_fit"] })
            }
          >
            <option value="height">Hauteur</option>
            <option value="width">Largeur</option>
          </select>
        </label>

        <label className="block">
          <FieldLabel>Couleur sous-titres</FieldLabel>
          <input
            type="color"
            value={value.caption_color}
            onChange={(e) => patch({ caption_color: e.target.value })}
            className="h-10 w-full cursor-pointer rounded-lg border border-ink-600 bg-ink-900 p-1"
          />
        </label>

        <label className="block">
          <FieldLabel>Couleur highlight</FieldLabel>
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
          label="Échelle gameplay"
          value={Number(value.gameplay_scale.toFixed(2))}
          min={0.6}
          max={1.8}
          step={0.05}
          onChange={(n) => patch({ gameplay_scale: n })}
        />
        <Range
          label="Échelle caméra"
          value={Number(value.camera_scale.toFixed(2))}
          min={0.6}
          max={1.8}
          step={0.05}
          onChange={(n) => patch({ camera_scale: n })}
        />
        <Range
          label="Gameplay X"
          value={value.gameplay_offset_x}
          min={-40}
          max={40}
          step={1}
          suffix="%"
          onChange={(n) => patch({ gameplay_offset_x: n })}
        />
        <Range
          label="Gameplay Y"
          value={value.gameplay_offset_y}
          min={-40}
          max={40}
          step={1}
          suffix="%"
          onChange={(n) => patch({ gameplay_offset_y: n })}
        />
        <Range
          label="Caméra X"
          value={value.camera_offset_x}
          min={-40}
          max={40}
          step={1}
          suffix="%"
          onChange={(n) => patch({ camera_offset_x: n })}
        />
        <Range
          label="Caméra Y"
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
