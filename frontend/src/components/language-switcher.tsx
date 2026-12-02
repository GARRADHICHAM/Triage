"use client";

import { useLocale } from "next-intl";

import { Link, usePathname } from "@/i18n/navigation";
import { routing } from "@/i18n/routing";

export function LanguageSwitcher({ label }: { label: string }) {
  const pathname = usePathname();
  const current = useLocale();
  return (
    <div className="flex items-center gap-1 text-sm" aria-label={label}>
      {routing.locales.map((locale) => (
        <Link
          key={locale}
          href={pathname}
          locale={locale}
          aria-current={locale === current ? "true" : undefined}
          className={`rounded px-2 py-1 uppercase ${
            locale === current ? "bg-accent text-white" : "text-muted hover:text-foreground"
          }`}
        >
          {locale}
        </Link>
      ))}
    </div>
  );
}
