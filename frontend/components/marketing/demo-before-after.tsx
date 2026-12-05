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
        className="animate-soft-pulse absolute top-1/2 left-1/2 -z-10 h-64 w-64 -translate-x-1/2 -translate-y-1/2 rounded-full bg-brand-500/35 blur-3xl sm:h-80 sm:w-80"
      />

      <div
        className="relative flex items-center justify-center gap-2 px-1 sm:gap-3 sm:px-2 md:gap-4"
        style={{ perspective: "1200px" }}
      >
        {/* Before: livestream */}
        <div
          className="relative z-[1] w-[56%] min-w-0 max-w-[280px] shrink"
          style={{
            transform: "rotateX(8deg) rotateY(-14deg) translateZ(12px)",
            transformStyle: "preserve-3d",
          }}
        >
          <div className="animate-float" style={{ animationDuration: "6.2s" }}>
            <div className="depth-panel overflow-hidden rounded-xl sm:rounded-2xl">
              <div className="border-b border-white/10 bg-ink-900/90 px-2 py-1 sm:px-3 sm:py-1.5">
                <div className="flex items-center gap-1 sm:gap-1.5">
                  <span className="size-1 rounded-full bg-white/25 sm:size-1.5" />
                  <span className="size-1 rounded-full bg-white/25 sm:size-1.5" />
                  <span className="size-1 rounded-full bg-white/25 sm:size-1.5" />
                  <span className="ml-1.5 truncate text-[9px] tracking-wide text-ink-400 sm:ml-2 sm:text-[10px]">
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
                <span className="absolute top-1.5 left-1.5 inline-flex items-center gap-1 rounded bg-danger-500 px-1 py-0.5 text-[8px] font-semibold tracking-wide text-white shadow-md sm:top-2.5 sm:left-2.5 sm:gap-1.5 sm:rounded-md sm:px-1.5 sm:text-[10px]">
                  <span className="animate-live-dot size-1 rounded-full bg-white sm:size-1.5" />
                  LIVE
                </span>
              </div>
            </div>
            <p className="mt-2 text-center text-[10px] font-medium tracking-wide text-ink-400 sm:mt-3 sm:text-xs">
              {t("demoBeforeLabel")}
            </p>
          </div>
        </div>

        {/* Arrow between live and highlight */}
        <div
          aria-hidden
          className="relative z-[2] flex size-8 shrink-0 items-center justify-center rounded-xl border border-white/15 bg-ink-850 text-brand-300 shadow-lg shadow-brand-500/25 sm:size-10 sm:rounded-2xl sm:shadow-xl sm:shadow-brand-500/30 md:size-11"
          style={{ transform: "rotateX(6deg) translateZ(40px)" }}
        >
          <svg viewBox="0 0 24 24" className="size-4 sm:size-5">
            <path
              fill="currentColor"
              d="M13.2 5.3 19.9 12l-6.7 6.7-1.4-1.4 4.3-4.3H4v-2h12.1l-4.3-4.3z"
            />
          </svg>
        </div>

        {/* After: highlight */}
        <div
          className="relative z-[3] w-[34%] min-w-0 max-w-[168px] shrink"
          style={{
            transform: "rotateX(6deg) rotateY(12deg) translateZ(28px)",
            transformStyle: "preserve-3d",
          }}
        >
          <div className="animate-float" style={{ animationDuration: "5.4s", animationDelay: "0.5s" }}>
            <div className="depth-panel relative overflow-hidden rounded-[1.25rem] p-[2px] sm:rounded-[1.85rem] sm:p-[3px]">
              <div className="relative overflow-hidden rounded-[1.1rem] bg-ink-950 sm:rounded-[1.65rem]">
                <div className="absolute top-1.5 left-1/2 z-10 h-1 w-8 -translate-x-1/2 rounded-full bg-black/70 sm:top-2 sm:h-1.5 sm:w-12" />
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
                  <span className="absolute top-2 right-1.5 rounded bg-black/55 px-1 py-0.5 font-mono text-[8px] text-white sm:top-3 sm:right-2.5 sm:rounded-md sm:px-1.5 sm:text-[10px]">
                    {t("demoAfterBadge")}
                  </span>
                </div>
              </div>
            </div>
            <p className="mt-2 text-center text-[10px] font-medium tracking-wide text-ink-400 sm:mt-3 sm:text-xs">
              {t("demoAfterLabel")}
            </p>
          </div>
        </div>
      </div>

      <figcaption className="mt-3 text-center text-[10px] text-ink-500 sm:mt-4 sm:text-xs">
        {t("demoFigcaption")}
      </figcaption>
    </figure>
  );
}
