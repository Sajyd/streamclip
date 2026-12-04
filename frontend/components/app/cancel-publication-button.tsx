"use client";

import { useTranslations } from "next-intl";
import { useActionState } from "react";

import { cancelPublicationAction } from "@/app/actions/social";
import { buttonClasses } from "@/components/ui/button";
import { useActionToast } from "@/components/ui/toast";
import { idleState, type FormState } from "@/lib/form-state";

export function CancelPublicationButton({ publicationId }: { publicationId: string }) {
  const t = useTranslations("calendar");
  const [state, formAction, pending] = useActionState(
    cancelPublicationAction,
    idleState as FormState,
  );
  useActionToast(state);
  return (
    <form action={formAction}>
      <input type="hidden" name="publication_id" value={publicationId} />
      <button
        type="submit"
        disabled={pending}
        className={buttonClasses({ variant: "secondary", size: "sm" })}
      >
        {pending ? t("cancelPending") : t("cancel")}
      </button>
    </form>
  );
}
