import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { hasLocale, NextIntlClientProvider } from "next-intl";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { type ReactNode, Suspense } from "react";

import { LanguageSwitcher } from "@/components/language-switcher";
import { Link } from "@/i18n/navigation";
import { routing } from "@/i18n/routing";

import "../globals.css";

export const metadata: Metadata = {
  title: "Triage",
  description: "AI-assisted customer support: review queue and dashboard.",
};

export function generateStaticParams() {
  return routing.locales.map((locale) => ({ locale }));
}

export default async function LocaleLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ locale: string }>;
}) {
  const { locale } = await params;
  if (!hasLocale(routing.locales, locale)) notFound();
  setRequestLocale(locale);
  const t = await getTranslations({ locale, namespace: "App" });

  return (
    <html lang={locale}>
      <body className="min-h-screen antialiased">
        <NextIntlClientProvider>
          <header className="border-b border-border bg-surface">
            <div className="mx-auto flex max-w-7xl items-center gap-6 px-4 py-3">
              <Link href="/review" className="flex items-baseline gap-2">
                <span className="text-lg font-bold text-accent">{t("title")}</span>
                <span className="hidden text-sm text-muted sm:inline">{t("tagline")}</span>
              </Link>
              <nav className="flex gap-4 text-sm font-medium">
                <Link href="/review" className="hover:text-accent">
                  {t("nav.queue")}
                </Link>
                <Link href="/dashboard" className="hover:text-accent">
                  {t("nav.dashboard")}
                </Link>
              </nav>
              <div className="ml-auto">
                {/* usePathname() is request-time data on dynamic routes */}
                <Suspense fallback={null}>
                  <LanguageSwitcher label={t("language")} />
                </Suspense>
              </div>
            </div>
          </header>
          <main className="mx-auto max-w-7xl px-4 py-6">{children}</main>
        </NextIntlClientProvider>
      </body>
    </html>
  );
}
