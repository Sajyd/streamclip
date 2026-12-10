"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

/** Refresh the admin page while the speech GPU is still booting. */
export function SpeechSpotWatch({ active }: { active: boolean }) {
  const router = useRouter();
  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => {
      if (document.visibilityState === "hidden") return;
      router.refresh();
    }, 8000);
    return () => window.clearInterval(id);
  }, [active, router]);
  return null;
}
