"use client";

import { usePathname } from "next/navigation";
import { useTranslations } from "next-intl";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";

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
type MenuBox = { top: number; left: number; width: number };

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
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState<MenuBox | null>(null);
  const categoryActive = category.items.some((item) => isActivePath(pathname, item.href));

  const place = useCallback(() => {
    const trigger = buttonRef.current;
    if (!trigger) return;
    const rect = trigger.getBoundingClientRect();
    const width = Math.min(224, Math.max(176, window.innerWidth - 16));
    let left = align === "right" ? rect.right - width : rect.left;
    left = Math.max(8, Math.min(left, window.innerWidth - width - 8));
    const top = rect.bottom + 8;
    setBox({ top, left, width });
  }, [align]);

  useEffect(() => {
    if (!open) {
      setBox(null);
      return;
    }

    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open, place]);

  useEffect(() => {
    if (!open) return;

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }

    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  const triggerClass = cx(
    "inline-flex min-h-11 touch-manipulation items-center gap-1.5 rounded-xl px-3 py-2 text-sm whitespace-nowrap transition-colors sm:px-3.5",
    open || categoryActive
      ? "bg-white/10 text-white"
      : "text-ink-300 hover:bg-white/5 hover:text-white",
  );

  return (
    <div className="relative shrink-0">
      <button
        ref={buttonRef}
        type="button"
        aria-expanded={open}
        aria-haspopup="menu"
        aria-controls={menuId}
        onClick={onToggle}
        className={triggerClass}
      >
        {category.label}
        <Chevron open={open} />
      </button>

      {open && box
        ? createPortal(
            <>
              <div className="fixed inset-0 z-[190]" aria-hidden onClick={onClose} />
              <div
                ref={menuRef}
                id={menuId}
                role="menu"
                aria-label={category.label}
                style={{ top: box.top, left: box.left, width: box.width }}
                className="fixed z-[200] rounded-2xl border border-white/10 bg-ink-900/95 p-1.5 shadow-[0_20px_50px_-24px_rgba(0,0,0,0.9)] backdrop-blur-md"
              >
                <p className="px-3 pt-1.5 pb-1 text-[11px] font-medium tracking-wide text-ink-400 uppercase">
                  {category.label}
                </p>
                <ul className="flex flex-col gap-0.5">
                  {category.items.map((item) => {
                    const active = isActivePath(pathname, item.href);
                    return (
                      <li key={item.href} role="none">
                        <a
                          role="menuitem"
                          href={item.href}
                          aria-current={active ? "page" : undefined}
                          onClick={onClose}
                          className={cx(
                            "flex min-h-11 touch-manipulation items-center rounded-xl px-3 py-2 text-sm transition-colors",
                            active
                              ? "bg-white/10 text-white"
                              : "text-ink-200 hover:bg-white/5 hover:text-white",
                          )}
                        >
                          {item.label}
                        </a>
                      </li>
                    );
                  })}
                </ul>
              </div>
            </>,
            document.body,
          )
        : null}
    </div>
  );
}

export function AppNav() {
  const t = useTranslations("nav");
  const pathname = usePathname();
  const [openCategory, setOpenCategory] = useState<Category["id"] | null>(null);
  const home = { href: "/dashboard", label: t("dashboard") };
  const homeActive = pathname === home.href;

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

  const close = useCallback(() => setOpenCategory(null), []);

  useEffect(() => {
    setOpenCategory(null);
  }, [pathname]);

  return (
    <nav aria-label={t("app")} className="flex w-full min-w-0 flex-wrap items-center justify-center gap-1">
      <a
        href={home.href}
        aria-current={homeActive ? "page" : undefined}
        className={cx(
          "inline-flex min-h-11 shrink-0 touch-manipulation items-center rounded-xl px-3 py-2 text-sm whitespace-nowrap transition-colors sm:px-3.5",
          homeActive
            ? "bg-white/10 text-white"
            : "text-ink-300 hover:bg-white/5 hover:text-white",
        )}
      >
        {home.label}
      </a>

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
          onClose={close}
        />
      ))}
    </nav>
  );
}
