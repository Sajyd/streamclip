"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useTranslations } from "next-intl";
import { useEffect, useId, useRef, useState } from "react";

import { cx } from "@/lib/format";

function isActivePath(pathname: string, href: string) {
  return pathname === href || pathname.startsWith(`${href}/`);
}

function Chevron({ open }: { open: boolean }) {
  return (
    <svg
      aria-hidden
      viewBox="0 0 16 16"
      fill="none"
      className={cx("size-3.5 shrink-0 transition-transform", open && "rotate-180")}
    >
      <path
        d="M4 6.5 8 10.5 12 6.5"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

type NavItem = { href: string; label: string };
type Category = { id: "contenu" | "organisation" | "compte"; label: string; items: NavItem[] };

function CategoryDropdown({
  category,
  pathname,
  open,
  align = "left",
  onToggle,
  onClose,
}: {
  category: Category;
  pathname: string;
  open: boolean;
  align?: "left" | "right";
  onToggle: () => void;
  onClose: () => void;
}) {
  const menuId = useId();
  const rootRef = useRef<HTMLDivElement>(null);
  const categoryActive = category.items.some((item) => isActivePath(pathname, item.href));

  useEffect(() => {
    if (!open) return;

    function onPointerDown(event: MouseEvent) {
      if (!rootRef.current?.contains(event.target as Node)) {
        onClose();
      }
    }

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }

    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open, onClose]);

  return (
    <div ref={rootRef} className="relative shrink-0">
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="menu"
        aria-controls={menuId}
        onClick={onToggle}
        className={cx(
          "inline-flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-sm whitespace-nowrap transition-colors sm:px-3.5",
          open || categoryActive
            ? "bg-white/10 text-white"
            : "text-ink-300 hover:bg-white/5 hover:text-white",
        )}
      >
        {category.label}
        <Chevron open={open} />
      </button>

      {open ? (
        <div
          id={menuId}
          role="menu"
          aria-label={category.label}
          className={cx(
            "absolute top-full z-[90] mt-2 min-w-44 rounded-2xl border border-white/10 bg-ink-900/95 p-1.5 shadow-[0_20px_50px_-24px_rgba(0,0,0,0.9)] backdrop-blur-md",
            align === "right" ? "right-0" : "left-0",
          )}
        >
          <p className="px-3 pt-1.5 pb-1 text-[11px] font-medium tracking-wide text-ink-400 uppercase">
            {category.label}
          </p>
          <ul className="flex flex-col gap-0.5">
            {category.items.map((item) => {
              const active = isActivePath(pathname, item.href);
              return (
                <li key={item.href} role="none">
                  <Link
                    role="menuitem"
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    onClick={onClose}
                    className={cx(
                      "block rounded-xl px-3 py-2 text-sm transition-colors",
                      active
                        ? "bg-white/10 text-white"
                        : "text-ink-200 hover:bg-white/5 hover:text-white",
                    )}
                  >
                    {item.label}
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

export function AppNav() {
  const t = useTranslations("nav");
  const pathname = usePathname();
  const [openCategory, setOpenCategory] = useState<Category["id"] | null>(null);
  const home = { href: "/dashboard", label: t("dashboard") };
  const homeActive = isActivePath(pathname, home.href);

  const categories: Category[] = [
    {
      id: "contenu",
      label: t("content"),
      items: [
        { href: "/live", label: t("live") },
        { href: "/highlights", label: t("highlights") },
        { href: "/clips", label: t("clips") },
      ],
    },
    {
      id: "organisation",
      label: t("organization"),
      items: [
        { href: "/calendar", label: t("calendar") },
        { href: "/guide", label: t("guide") },
      ],
    },
    {
      id: "compte",
      label: t("account"),
      items: [
        { href: "/billing", label: t("billing") },
        { href: "/settings", label: t("settings") },
      ],
    },
  ];

  useEffect(() => {
    setOpenCategory(null);
  }, [pathname]);

  return (
    <nav aria-label={t("app")} className="flex max-w-full items-center gap-1 px-1">
      <Link
        href={home.href}
        aria-current={homeActive ? "page" : undefined}
        className={cx(
          "shrink-0 rounded-xl px-3 py-1.5 text-sm whitespace-nowrap transition-colors sm:px-3.5",
          homeActive
            ? "bg-white/10 text-white"
            : "text-ink-300 hover:bg-white/5 hover:text-white",
        )}
      >
        {home.label}
      </Link>

      <div className="mx-1 hidden h-4 w-px bg-white/10 sm:block" aria-hidden />

      {categories.map((category, index) => (
        <CategoryDropdown
          key={category.id}
          category={category}
          pathname={pathname}
          open={openCategory === category.id}
          align={index === categories.length - 1 ? "right" : "left"}
          onToggle={() =>
            setOpenCategory((current) => (current === category.id ? null : category.id))
          }
          onClose={() => setOpenCategory(null)}
        />
      ))}
    </nav>
  );
}
