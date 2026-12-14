"use client";

import { useTranslations } from "next-intl";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { cx } from "@/lib/format";

export function AdminNav() {
  const t = useTranslations("admin");
  const pathname = usePathname();
  const links = [
    { href: "/admin", label: t("navOverview"), exact: true },
    { href: "/admin/users", label: t("navUsers") },
    { href: "/admin/subscriptions", label: t("navSubscriptions") },
    { href: "/admin/costs", label: t("navCosts") },
    { href: "/admin/lives", label: t("navLives") },
    { href: "/admin/clips", label: t("navClips") },
    { href: "/admin/exports", label: t("navExports") },
  ];
  return (
    <nav aria-label={t("navAria")} className="flex flex-wrap items-center gap-1">
      {links.map((link) => {
        const active = link.exact
          ? pathname === link.href
          : pathname === link.href || pathname.startsWith(`${link.href}/`);
        return (
          <Link
            key={link.href}
            href={link.href}
            aria-current={active ? "page" : undefined}
            className={cx(
              "rounded-xl px-3 py-1.5 text-sm whitespace-nowrap transition-colors",
              active
                ? "bg-white/10 text-white"
                : "text-ink-300 hover:bg-white/5 hover:text-white",
            )}
          >
            {link.label}
          </Link>
        );
      })}
    </nav>
  );
}