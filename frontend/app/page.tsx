import { getTranslations } from "next-intl/server";
import { Suspense } from "react";

import { ConceptFlow } from "@/components/marketing/concept-flow";
import { DemoBeforeAfterLoader } from "@/components/marketing/demo-before-after-loader";
import { AvailabilityNotice, Pricing, PricingFallback } from "@/components/marketing/pricing";
import { SiteFooter, SiteHeader } from "@/components/marketing/site-chrome";
import { ButtonLink } from "@/components/ui/button";
import { ToastOnMount } from "@/components/ui/toast";

function SectionHeading({
  eyebrow,
  title,
  intro,
}: {
  eyebrow: string;
  title: string;
  intro?: string;
}) {
  return (
    <div className="mx-auto max-w-2xl text-center">
      <p className="text-xs font-medium tracking-[0.22em] text-brand-300 uppercase">{eyebrow}</p>
      <h2 className="mt-3 text-3xl font-semibold tracking-tight text-white sm:text-4xl">{title}</h2>
      {intro ? <p className="mt-4 text-base leading-relaxed text-ink-300">{intro}</p> : null}
    </div>
  );
}

/** Confirmation shown after an account deletion (see deleteAccountAction). */
async function AccountDeletedNotice({ searchParams }: { searchParams: PageProps<"/">["searchParams"] }) {
  if ((await searchParams).compte !== "supprime") {
    return null;
  }
  const t = await getTranslations("marketing");
  return <ToastOnMount tone="success" message={t("accountDeleted")} />;
}

export default async function HomePage({ searchParams }: PageProps<"/">) {
  const t = await getTranslations("marketing");

  const features = [
    { title: t("feature1Title"), body: t("feature1Body") },
    { title: t("feature2Title"), body: t("feature2Body") },
    { title: t("feature3Title"), body: t("feature3Body") },
    { title: t("feature4Title"), body: t("feature4Body") },
    { title: t("feature5Title"), body: t("feature5Body") },
    { title: t("feature6Title"), body: t("feature6Body") },
  ];

  const questions = [
    { question: t("faq1Q"), answer: t("faq1A") },
    { question: t("faq2Q"), answer: t("faq2A") },
    { question: t("faq3Q"), answer: t("faq3A") },
    { question: t("faq4Q"), answer: t("faq4A") },
    { question: t("faq5Q"), answer: t("faq5A") },
    { question: t("faq6Q"), answer: t("faq6A") },
    { question: t("faq7Q"), answer: t("faq7A") },
    { question: t("faq8Q"), answer: t("faq8A") },
  ];

  return (
    <div className="page-glow flex min-h-full flex-1 flex-col">
      <SiteHeader />
      <main id="contenu" className="flex-1">
        <Suspense fallback={null}>
          <AccountDeletedNotice searchParams={searchParams} />
        </Suspense>
        <Suspense fallback={null}>
          <AvailabilityNotice />
        </Suspense>

        <section className="relative overflow-hidden">
          <div
            aria-hidden
            className="pointer-events-none absolute inset-x-0 top-0 h-[520px] bg-[radial-gradient(ellipse_at_center,rgba(0,19,222,0.22),transparent_65%)]"
          />
          <div className="relative mx-auto grid w-full max-w-6xl items-center gap-10 px-4 py-16 sm:px-6 lg:grid-cols-[1.05fr_0.95fr] lg:gap-10 lg:py-24">
            <div className="animate-fade-up">
              <p className="text-sm font-medium tracking-[0.2em] text-brand-300 uppercase">
                {t("heroEyebrow")}
              </p>
              <h1 className="mt-4 text-4xl font-semibold tracking-tight text-white sm:text-5xl lg:text-[3.45rem] lg:leading-[1.06]">
                {t("heroTitleBefore")}{" "}
                <span className="text-gradient">{t("heroTitleHighlight")}</span>
              </h1>
              <p className="mt-6 max-w-xl text-lg leading-relaxed text-ink-300">{t("heroBody")}</p>
              <div className="mt-9 flex flex-wrap gap-3">
                <ButtonLink href="/register" size="lg">
                  {t("ctaStart")}
                </ButtonLink>
                <ButtonLink href="/#tarifs" size="lg" variant="secondary">
                  {t("ctaPricing")}
                </ButtonLink>
              </div>
              <p className="mt-5 text-sm text-ink-400">{t("heroNote")}</p>
            </div>
            <Suspense fallback={null}>
              <DemoBeforeAfterLoader />
            </Suspense>
          </div>

          <div className="relative mx-auto w-full max-w-6xl px-4 pb-20 sm:px-6 lg:pb-28">
            <ConceptFlow />
          </div>
        </section>

        <section id="fonctionnalites" className="scroll-mt-20 border-t border-white/5 py-20 sm:py-24">
          <div className="mx-auto w-full max-w-6xl px-4 sm:px-6">
            <SectionHeading
              eyebrow={t("featuresEyebrow")}
              title={t("featuresTitle")}
              intro={t("featuresIntro")}
            />
            <div className="mt-14 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {features.map((feature) => (
                <article key={feature.title} className="surface p-6 sm:p-7">
                  <div
                    aria-hidden
                    className="mb-4 h-1 w-10 rounded-full bg-gradient-to-r from-brand-400 to-flare-400"
                  />
                  <h3 className="font-semibold text-white">{feature.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-ink-300">{feature.body}</p>
                </article>
              ))}
            </div>
          </div>
        </section>

        <section id="tarifs" className="scroll-mt-20 border-t border-white/5 py-20 sm:py-24">
          <div className="mx-auto w-full max-w-7xl px-4 sm:px-6">
            <SectionHeading
              eyebrow={t("pricingEyebrow")}
              title={t("pricingTitle")}
              intro={t("pricingIntro")}
            />
            <div className="mt-12">
              <Suspense fallback={<PricingFallback />}>
                <Pricing />
              </Suspense>
            </div>
          </div>
        </section>

        <section id="faq" className="scroll-mt-20 border-t border-white/5 py-20 sm:py-24">
          <div className="mx-auto w-full max-w-3xl px-4 sm:px-6">
            <SectionHeading eyebrow={t("faqEyebrow")} title={t("faqTitle")} />
            <div className="surface mt-10 divide-y divide-white/10 overflow-hidden p-0">
              {questions.map((item) => (
                <details key={item.question} className="group px-5 py-4 open:bg-white/[0.02]">
                  <summary className="flex cursor-pointer list-none items-center justify-between gap-4 font-medium text-white">
                    {item.question}
                    <span
                      aria-hidden
                      className="flex size-7 shrink-0 items-center justify-center rounded-xl border border-white/10 bg-ink-900 text-brand-300 transition-transform group-open:rotate-45"
                    >
                      +
                    </span>
                  </summary>
                  <p className="mt-3 max-w-prose text-sm leading-relaxed text-ink-300">{item.answer}</p>
                </details>
              ))}
            </div>
          </div>
        </section>

        <section className="border-t border-white/5 py-20 sm:py-24">
          <div className="mx-auto w-full max-w-3xl px-4 text-center sm:px-6">
            <div className="surface relative overflow-hidden px-6 py-12 sm:px-10">
              <div
                aria-hidden
                className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_at_top,rgba(0,19,222,0.28),transparent_60%)]"
              />
              <div className="relative">
                <h2 className="text-3xl font-semibold tracking-tight text-white sm:text-4xl">
                  {t("ctaTitle")}
                </h2>
                <p className="mt-4 text-ink-300">{t("ctaBody")}</p>
                <ButtonLink href="/register" size="lg" className="mt-8">
                  {t("ctaStart")}
                </ButtonLink>
              </div>
            </div>
          </div>
        </section>
      </main>
      <SiteFooter />
    </div>
  );
}
