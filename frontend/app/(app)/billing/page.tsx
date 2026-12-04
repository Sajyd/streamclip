import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import { Suspense } from "react";

import { checkoutAction, portalAction } from "@/app/actions/billing";
import { AutoRefresh } from "@/components/app/auto-refresh";
import { PlanSummary, QuotaSummary } from "@/components/app/billing-widgets";
import { PlanCard, PlanGrid } from "@/components/plan-card";
import { Form, SubmitButton } from "@/components/ui/form";
import { Card, CardDescription, CardTitle, Notice, Skeleton } from "@/components/ui/primitives";
import { ToastOnMount } from "@/components/ui/toast";
import { getBillingOverview, getPublicInfo, requireSession } from "@/lib/dal";
import type { BillingOverview, Plan } from "@/types/api";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("billing");
  return { title: t("metaTitle") };
}

const PATH = "/billing";

type SearchParams = PageProps<"/billing">["searchParams"];

type BillingT = Awaited<ReturnType<typeof getTranslations<"billing">>>;

function CheckoutOutcome({
  outcome,
  overview,
  t,
}: {
  outcome: string | undefined;
  overview: BillingOverview;
  t: BillingT;
}) {
  if (outcome === "canceled") {
    return <ToastOnMount tone="info" message={t("checkoutCanceled")} />;
  }
  if (outcome !== "success") {
    return null;
  }
  if (overview.is_paid) {
    return (
      <ToastOnMount
        tone="success"
        message={t("checkoutSuccess", { plan: overview.plan.name })}
      />
    );
  }
  return (
    <>
      <AutoRefresh />
      <Notice tone="brand" title={t("checkoutActivatingTitle")}>
        {t("checkoutActivatingBody")}
      </Notice>
    </>
  );
}

function planAction(plan: Plan, overview: BillingOverview, t: BillingT) {
  if (plan.code === overview.plan.code || overview.is_paid) {
    return null;
  }
  if (!plan.purchasable || !overview.billing_available || !overview.can_manage) {
    return null;
  }
  return (
    <Form action={checkoutAction} className="space-y-2">
      <input type="hidden" name="plan_code" value={plan.code} />
      <SubmitButton className="w-full" pendingLabel={t("choosePlanPending")}>
        {t("choosePlan", { name: plan.name })}
      </SubmitButton>
    </Form>
  );
}

async function Billing({ searchParams }: { searchParams: SearchParams }) {
  const t = await getTranslations("billing");
  const { token, me } = await requireSession(PATH);
  const [overview, info, query] = await Promise.all([
    getBillingOverview(token, PATH),
    getPublicInfo(),
    searchParams,
  ]);
  const outcome = Array.isArray(query.checkout) ? query.checkout[0] : query.checkout;
  const timeZone = me.user.timezone;
  const canOpenPortal = overview.has_billing_account && overview.can_manage && overview.billing_available;
  const salesClosed =
    overview.billing_available && !overview.is_paid && info !== null && !info.catalog.items.some((plan) => plan.purchasable);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-white">{t("title")}</h1>
        <p className="mt-1 text-sm text-ink-300">{t("subtitle")}</p>
      </div>

      <CheckoutOutcome outcome={outcome} overview={overview} t={t} />

      {overview.payment_failed ? (
        <ToastOnMount tone="error" message={t("paymentFailed")} />
      ) : null}

      {!overview.billing_available ? (
        <Notice tone="warn" title={t("paymentUnavailableTitle")}>
          {t("paymentUnavailableBody")}
        </Notice>
      ) : salesClosed ? (
        <Notice tone="brand" title={t("salesClosedTitle")}>
          {t("salesClosedBody")}
        </Notice>
      ) : overview.billing_test_mode ? (
        <Notice tone="warn" title={t("stripeTestTitle")}>
          {t("stripeTestBody")}
        </Notice>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-2">
        <PlanSummary overview={overview} timeZone={timeZone} />
        <QuotaSummary overview={overview} timeZone={timeZone} />
      </div>

      {canOpenPortal ? (
        <Card>
          <CardTitle>{t("manageTitle")}</CardTitle>
          <CardDescription>{t("manageDesc")}</CardDescription>
          <Form action={portalAction} className="mt-4 space-y-2">
            <SubmitButton variant="secondary" pendingLabel={t("openPortalPending")}>
              {t("openPortal")}
            </SubmitButton>
          </Form>
        </Card>
      ) : null}

      {!overview.can_manage ? (
        <Notice tone="neutral">{t("adminOnly")}</Notice>
      ) : null}

      <section aria-labelledby="offres">
        <h2 id="offres" className="text-lg font-semibold text-white">
          {t("plansHeading")}
        </h2>
        <p className="mt-1 mb-5 text-sm text-ink-300">
          {overview.is_paid ? t("plansIntroPaid") : t("plansIntroFree")}
        </p>
        {info ? (
          <PlanGrid>
            {info.catalog.items.map((plan) => (
              <PlanCard
                key={plan.code}
                plan={plan}
                current={plan.code === overview.plan.code}
                highlighted={plan.code === overview.plan.code}
                action={planAction(plan, overview, t)}
              />
            ))}
          </PlanGrid>
        ) : (
          <Notice tone="warn">{t("catalogError")}</Notice>
        )}
      </section>
    </div>
  );
}

async function BillingSkeleton() {
  const t = await getTranslations("billing");
  return (
    <div className="space-y-6" aria-busy aria-label={t("loadingAria")}>
      <Skeleton className="h-10 w-48" />
      <div className="grid gap-6 lg:grid-cols-2">
        <Skeleton className="h-56" />
        <Skeleton className="h-56" />
      </div>
      <Skeleton className="h-96" />
    </div>
  );
}

export default function BillingPage({ searchParams }: PageProps<"/billing">) {
  return (
    <Suspense fallback={<BillingSkeleton />}>
      <Billing searchParams={searchParams} />
    </Suspense>
  );
}