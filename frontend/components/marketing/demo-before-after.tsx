"use client";

import { useEffect, useRef } from "react";
import { useTranslations } from "next-intl";

type DemoBeforeAfterProps = {
  streamUrl: string;
  highlightUrl: string;
};

/**
 * Real before → after demo: landscape livestream vs vertical highlight.
 * Videos play muted when the figure enters the viewport.
 */
export function DemoBeforeAfter({ streamUrl, highlightUrl }: DemoBeforeAfterProps) {
  const t = useTranslations("marketingExtra");
  const rootRef = useRef<HTMLElement>(null);
  const streamRef = useRef<HTMLVideoElement>(null);
  const highlightRef = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;

    const videos = [streamRef.current, highlightRef.current].filter(
      (node): node is HTMLVideoElement => node !== null,
    );

    const observer = new IntersectionObserver(
      ([entry]) => {
        for (const video of videos) {
          if (entry?.isIntersecting) {
            void video.play().catch(() => {
              /* autoplay can fail without a gesture; controls remain */
            });
          } else {
            video.pause();
          }
        }
      },
      { threshold: 0.35 },
    );

    observer.observe(root);
    return () => observer.disconnect();
  }, []);

  return (
    <figure
      ref={rootRef}
      className="relative mx-auto w-full max-w-xl animate-fade-up [animation-delay:160ms]"
    >
      <div
        aria-hidden
        className="animate-soft-pulse absolute top-1/2 left-1/2 -z-10 h-80 w-80 -translate-x-1/2 -translate-y-1/2 rounded-full bg-brand-500/35 blur-3xl"
      />
      <div
        aria-hidden
        className="absolute right-4 bottom-12 -z-10 h-44 w-44 rounded-full bg-brand-400/20 blur-3xl"
      />

      <div
        className="relative mx-auto h-[420px] w-full sm:h-[460px]"
        style={{ perspective: "1200px" }}
      >
        <div
          aria-hidden
          className="absolute bottom-6 left-1/2 h-12 w-72 -translate-x-1/2 rounded-[100%] bg-black/60 blur-2xl"
        />

        <div
          aria-hidden
          className="absolute top-16 left-1/2 h-52 w-80 -translate-x-1/2 rounded-3xl border border-white/5 bg-ink-850/50"
          style={{ transform: "translateX(-50%) rotateX(14deg) rotateY(18deg) translateZ(-90px)" }}
        />

        <div
          className="absolute top-[18%] left-[2%] z-[1] w-[56%] max-w-[280px] sm:left-[4%]"
          style={{
            transform: "rotateX(10deg) rotateY(-22deg) translateZ(20px)",
            transformStyle: "preserve-3d",
          }}
        >
          <div className="animate-float" style={{ animationDuration: "6.2s" }}>
            <div className="depth-panel overflow-hidden rounded-2xl">
              <div className="border-b border-white/10 bg-ink-900/90 px-3 py-1.5">
                <div className="flex items-center gap-1.5">
                  <span className="size-1.5 rounded-full bg-white/25" />
                  <span className="size-1.5 rounded-full bg-white/25" />
                  <span className="size-1.5 rounded-full bg-white/25" />
                  <span className="ml-2 text-[10px] tracking-wide text-ink-400">
                    {t("demoBeforeBadge")}
                  </span>
                </div>
              </div>
              <div className="relative aspect-video bg-ink-950">
                <video
                  ref={streamRef}
                  className="absolute inset-0 size-full object-cover"
                  src={streamUrl}
                  muted
                  loop
                  playsInline
                  preload="metadata"
                  aria-label={t("demoBeforeLabel")}
                />
                <span className="absolute top-2.5 left-2.5 inline-flex items-center gap-1.5 rounded-md bg-danger-500 px-1.5 py-0.5 text-[10px] font-semibold tracking-wide text-white shadow-md">
                  <span className="animate-live-dot size-1.5 rounded-full bg-white" />
                  LIVE
                </span>
              </div>
            </div>
            <p className="mt-3 text-center text-xs font-medium tracking-wide text-ink-400">
              {t("demoBeforeLabel")}
            </p>
          </div>
        </div>

        <div
          aria-hidden
          className="absolute top-[42%] left-1/2 z-[2] flex size-11 -translate-x-1/2 items-center justify-center rounded-2xl border border-white/15 bg-ink-850 text-brand-300 shadow-xl shadow-brand-500/30"
          style={{ transform: "translateX(-50%) rotateX(8deg) translateZ(50px)" }}
        >
          <svg viewBox="0 0 24 24" className="size-5">
            <path
              fill="currentColor"
              d="M13.2 5.3 19.9 12l-6.7 6.7-1.4-1.4 4.3-4.3H4v-2h12.1l-4.3-4.3z"
            />
          </svg>
        </div>

        <div
          className="absolute top-[6%] right-[1%] z-[3] w-[40%] max-w-[176px] sm:right-[3%]"
          style={{
            transform: "rotateX(8deg) rotateY(16deg) translateZ(70px)",
            transformStyle: "preserve-3d",
          }}
        >
          <div className="animate-float" style={{ animationDuration: "5.4s", animationDelay: "0.5s" }}>
            <div className="depth-panel relative overflow-hidden rounded-[1.85rem] p-[3px]">
              <div className="relative overflow-hidden rounded-[1.65rem] bg-ink-950">
                <div className="absolute top-2 left-1/2 z-10 h-1.5 w-12 -translate-x-1/2 rounded-full bg-black/70" />
                <div className="relative aspect-[9/16]">
                  <video
                    ref={highlightRef}
                    className="absolute inset-0 size-full object-cover"
                    src={highlightUrl}
                    muted
                    loop
                    playsInline
                    preload="metadata"
                    aria-label={t("demoAfterLabel")}
                  />
                  <span className="absolute top-3 right-2.5 rounded-md bg-black/55 px-1.5 py-0.5 font-mono text-[10px] text-white">
                    {t("demoAfterBadge")}
                  </span>
                </div>
              </div>
            </div>
            <p className="mt-3 text-center text-xs font-medium tracking-wide text-ink-400">
              {t("demoAfterLabel")}
            </p>
          </div>
        </div>
      </div>

      <figcaption className="mt-1 text-center text-xs text-ink-500">{t("demoFigcaption")}</figcaption>
    </figure>
  );
}
