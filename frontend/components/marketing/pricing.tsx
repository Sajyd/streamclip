import { getLocale, getTranslations } from "next-intl/server";
import { connection } from "next/server";

import { PlanCard, PlanGrid } from "@/components/plan-card";
import { ButtonLink } from "@/components/ui/button";
import { Notice, Skeleton } from "@/components/ui/primitives";
import { intlLocale, type Locale } from "@/i18n/config";
import { getPublicInfo } from "@/lib/dal";

const HIGHLIGHTED_PLAN = "creator";

/** Catalogue read from the API at request time: prices are never hard-coded. */
export async function Pricing() {
  // The API is not reachable while the site is being built.
  await connection();
  const t = await getTranslations("marketing");
  const locale = (await getLocale()) as Locale;
  const info = await getPublicInfo();
  if (!info) {
    return (
      <Notice tone="warn" title={t("pricingUnavailableTitle")}>
        {t("pricingUnavailableBody")}
      </Notice>
    );
  }
  const { catalog, meta } = info;
  const registrationOpen = meta.capabilities.registration_open;
  return (
    <div className="space-y-6">
      {meta.capabilities.billing_test_mode ? (
        <Notice tone="warn" title={t("pricingTestTitle")}>
          {t("pricingTestBody")}
        </Notice>
      ) : null}
      <PlanGrid>
        {catalog.items.map((plan) => (
          <PlanCard
            key={plan.code}
            plan={plan}
            highlighted={plan.code === HIGHLIGHTED_PLAN}
            action={
              registrationOpen ? (
                <ButtonLink
                  href="/register"
                  variant={plan.code === HIGHLIGHTED_PLAN ? "primary" : "secondary"}
                  className="w-full"
                >
                  {plan.price_cents === 0 ? t("ctaStart") : t("pricingChoose", { name: plan.name })}
                </ButtonLink>
              ) : null
            }
          />
        ))}
      </PlanGrid>
      <p className="text-center text-xs text-ink-400">
        {t("pricingVat", {
          rate: new Intl.NumberFormat(intlLocale(locale)).format(catalog.vat_rate_percent),
        })}
      </p>
    </div>
  );
}

export function PricingFallback() {
  return (
    <div className="grid gap-5 sm:grid-cols-2 xl:grid-cols-5" aria-busy>
      {Array.from({ length: 5 }, (_, index) => (
        <Skeleton key={index} className="h-96 rounded-2xl" />
      ))}
    </div>
  );
}

/** Banner only while lives/clips are still gated off. */
export async function AvailabilityNotice() {
  await connection();
  const info = await getPublicInfo();
  if (!info || info.meta.capabilities.live_processing) {
    return null;
  }
  const t = await getTranslations("marketing");
  return (
    <div className="mx-auto w-full max-w-6xl px-4 pt-6 sm:px-6">
      <Notice tone="brand" title={t("availabilityTitle")}>
        {t("availabilityBody")}
      </Notice>
    </div>
  );
}
