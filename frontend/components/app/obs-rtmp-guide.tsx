"use client";

import { useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { CopyField } from "@/components/app/ingest-credentials";
import { buttonClasses } from "@/components/ui/button";
import { cx } from "@/lib/format";

/** Pinned Multi RTMP build (OBS 32.x). Direct asset URLs — no GitHub hunting. */
const PLUGIN_VERSION = "0.7.4.5";
const PLUGIN_OBS_TARGET = "OBS 32.x";
const PLUGIN_DOWNLOADS = {
  windows: {
    label: "Windows",
    file: `obs-multi-rtmp-${PLUGIN_VERSION}-windows-x64-Installer.exe`,
    url: `https://github.com/sorayuki/obs-multi-rtmp/releases/download/${PLUGIN_VERSION}/obs-multi-rtmp-${PLUGIN_VERSION}-windows-x64-Installer.exe`,
  },
  mac: {
    label: "Mac",
    file: `obs-multi-rtmp-${PLUGIN_VERSION}-macos-universal.pkg`,
    url: `https://github.com/sorayuki/obs-multi-rtmp/releases/download/${PLUGIN_VERSION}/obs-multi-rtmp-${PLUGIN_VERSION}-macos-universal.pkg`,
  },
  linux: {
    label: "Linux",
    file: `obs-multi-rtmp-${PLUGIN_VERSION}-x86_64-linux-gnu-ubuntu-24.04.deb`,
    url: `https://github.com/sorayuki/obs-multi-rtmp/releases/download/${PLUGIN_VERSION}/obs-multi-rtmp-${PLUGIN_VERSION}-x86_64-linux-gnu-ubuntu-24.04.deb`,
  },
} as const;

type PluginOs = keyof typeof PLUGIN_DOWNLOADS;

export type Creds = { server: string; streamKey: string };

const OS_HINT_KEYS: Record<PluginOs, "osHintWindows" | "osHintMac" | "osHintLinux"> = {
  windows: "osHintWindows",
  mac: "osHintMac",
  linux: "osHintLinux",
};

const INSTALL_LINE_KEYS: Record<PluginOs, ["installWin1", "installWin2", "installWin3"] | ["installMac1", "installMac2", "installMac3"] | ["installLinux1", "installLinux2", "installLinux3"]> = {
  windows: ["installWin1", "installWin2", "installWin3"],
  mac: ["installMac1", "installMac2", "installMac3"],
  linux: ["installLinux1", "installLinux2", "installLinux3"],
};

function CredsCard({
  creds,
  emptyHint,
}: {
  creds: Creds | null;
  emptyHint?: string;
}) {
  const t = useTranslations("ingest");
  const hint = emptyHint ?? t("credsEmpty");
  if (!creds) {
    return (
      <p className="rounded-2xl border border-white/10 bg-ink-950/60 px-4 py-3 text-sm text-ink-300">
        {hint}
      </p>
    );
  }
  return (
    <div className="space-y-3 rounded-2xl border border-warn-400/35 bg-warn-400/10 p-4">
      <p className="text-xs font-semibold tracking-wide text-warn-400 uppercase">
        {t("pasteInSoftware")}
      </p>
      <CopyField label={t("server")} value={creds.server} />
      <CopyField label={t("secretKey")} value={creds.streamKey} />
    </div>
  );
}

function ActionTitle({ n, title }: { n?: number; title: string }) {
  return (
    <div className="flex items-center gap-3">
      {n != null ? (
        <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-brand-500 text-sm font-bold text-white">
          {n}
        </span>
      ) : null}
      <h3 className="text-lg font-semibold text-white">{title}</h3>
    </div>
  );
}

function OsPick({
  value,
  onChange,
}: {
  value: PluginOs;
  onChange: (v: PluginOs) => void;
}) {
  return (
    <div className="flex flex-wrap gap-2">
      {(Object.keys(PLUGIN_DOWNLOADS) as PluginOs[]).map((id) => (
        <button
          key={id}
          type="button"
          onClick={() => onChange(id)}
          className={cx(
            "rounded-full px-3.5 py-1.5 text-sm font-medium transition-colors",
            value === id
              ? "bg-brand-500 text-white"
              : "bg-ink-900 text-ink-400 hover:text-ink-200",
          )}
        >
          {PLUGIN_DOWNLOADS[id].label}
        </button>
      ))}
    </div>
  );
}

/** Step: download the plugin — one direct link per OS. */
export function PluginDownloadStep() {
  const t = useTranslations("ingest");
  return (
    <div className="space-y-5">
      <ActionTitle n={1} title={t("pluginDownloadTitle")} />
      <p className="text-sm text-ink-300">
        {t("pluginDownloadDesc", { version: PLUGIN_VERSION, obsTarget: PLUGIN_OBS_TARGET })}
      </p>
      <div className="grid gap-3 sm:grid-cols-3">
        {(Object.keys(PLUGIN_DOWNLOADS) as PluginOs[]).map((id) => {
          const item = PLUGIN_DOWNLOADS[id];
          return (
            <a
              key={id}
              href={item.url}
              download={item.file}
              target="_blank"
              rel="noreferrer"
              className="flex flex-col rounded-2xl border border-white/10 bg-ink-950/60 p-4 transition-colors hover:border-brand-400/50 hover:bg-brand-500/10"
            >
              <span className="text-base font-semibold text-white">{item.label}</span>
              <span className="mt-1 text-xs text-ink-400">{t(OS_HINT_KEYS[id])}</span>
              <span className="mt-3 text-sm font-medium text-brand-300">{t("pluginDownloadCta")}</span>
            </a>
          );
        })}
      </div>
      <p className="text-xs text-ink-500">{t("pluginLegacyHint")}</p>
    </div>
  );
}

/** Step: install the plugin. */
export function PluginInstallStep() {
  const t = useTranslations("ingest");
  const [os, setOs] = useState<PluginOs>("windows");
  const file = PLUGIN_DOWNLOADS[os].file;
  const lineKeys = INSTALL_LINE_KEYS[os];
  const lines = lineKeys.map((key) => t(key, { file }));

  return (
    <div className="space-y-5">
      <ActionTitle n={2} title={t("installTitle")} />
      <OsPick value={os} onChange={setOs} />
      <p className="text-sm text-ink-400">
        {t("installFile")}{" "}
        <code className="break-all text-ink-200">{file}</code>
      </p>
      <a
        href={PLUGIN_DOWNLOADS[os].url}
        download={file}
        target="_blank"
        rel="noreferrer"
        className={buttonClasses({ variant: "secondary", size: "sm" })}
      >
        {t("redownloadFor", { os: PLUGIN_DOWNLOADS[os].label })}
      </a>
      <ol className="space-y-3">
        {lines.map((line, i) => (
          <li key={lineKeys[i]} className="flex gap-3 text-sm text-ink-200">
            <span className="font-semibold text-brand-300">{i + 1}.</span>
            <span>{line}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

/** Step: verify the dock appears. */
export function PluginVerifyStep() {
  const t = useTranslations("ingest");
  return (
    <div className="space-y-5">
      <ActionTitle n={3} title={t("verifyTitle")} />
      <ol className="space-y-3 text-sm text-ink-200">
        <li className="flex gap-3">
          <span className="font-semibold text-brand-300">1.</span>
          <span>{t("verifyStep1")}</span>
        </li>
        <li className="flex gap-3">
          <span className="font-semibold text-brand-300">2.</span>
          <span>{t("verifyStep2")}</span>
        </li>
        <li className="flex gap-3">
          <span className="font-semibold text-brand-300">3.</span>
          <span>{t("verifyStep3")}</span>
        </li>
      </ol>
      <p className="rounded-2xl border border-white/10 bg-ink-950/60 px-4 py-3 text-sm text-ink-400">
        {t("verifyHint")}
      </p>
    </div>
  );
}

/** Step: paste STREAMCLIP server + key into the plugin. */
export function PluginConnectStep({ creds }: { creds: Creds | null }) {
  const t = useTranslations("ingest");
  const steps = ["connectStep1", "connectStep2", "connectStep3", "connectStep4", "connectStep5"] as const;
  return (
    <div className="space-y-5">
      <ActionTitle n={4} title={t("connectTitle")} />
      <CredsCard creds={creds} />
      <ol className="space-y-3 text-sm text-ink-200">
        {steps.map((key, i) => (
          <li key={key} className="flex gap-3">
            <span className="font-semibold text-brand-300">{i + 1}.</span>
            <span>{t(key)}</span>
          </li>
        ))}
      </ol>
      <p className="rounded-2xl border border-white/10 bg-ink-950/60 px-4 py-3 text-sm text-ink-300">
        {t("bitrateHint")}
      </p>
    </div>
  );
}

/** Short Streamlabs path (no Multi RTMP plugin). Creds live in StreamKeyManager above. */
export function StreamlabsConnectStep(_props?: { creds?: Creds | null }) {
  const t = useTranslations("ingest");
  const steps = [
    "streamlabsStep1",
    "streamlabsStep2",
    "streamlabsStep3",
    "streamlabsStep4",
  ] as const;
  return (
    <div className="space-y-5">
      <ActionTitle title={t("streamlabsTitle")} />
      <p className="rounded-2xl border border-white/10 bg-ink-950/60 px-4 py-3 text-sm text-ink-300">
        {t("streamlabsIntro")}
      </p>
      <ol className="space-y-3 text-sm text-ink-200">
        {steps.map((key, i) => (
          <li key={key} className="flex gap-3">
            <span className="font-semibold text-brand-300">{i + 1}.</span>
            <span>{t(key)}</span>
          </li>
        ))}
      </ol>
      <p className="rounded-2xl border border-white/10 bg-ink-950/60 px-4 py-3 text-sm text-ink-300">
        {t("streamlabsBitrateHint")}
      </p>
    </div>
  );
}

/** @deprecated kept for any leftover imports */
export function ObsSetupGuide({
  software,
  creds,
}: {
  software: "obs" | "streamlabs";
  creds?: Creds | null;
  children?: ReactNode;
}) {
  return software === "streamlabs" ? (
    <StreamlabsConnectStep creds={creds ?? null} />
  ) : (
    <PluginConnectStep creds={creds ?? null} />
  );
}

export function ObsRtmpGuide(props: {
  software: "obs" | "streamlabs";
  existingKey?: unknown;
  canManage?: boolean;
  ingestOnline?: boolean;
  rtmpUrl?: string | null;
}) {
  return <ObsSetupGuide software={props.software} />;
}