"use client";

import { useTranslations } from "next-intl";
import { useActionState, useState } from "react";
import { useFormStatus } from "react-dom";

import { isEdited } from "@/lib/review";

import { submitReview, type ReviewFormState } from "./actions";

function SubmitButtons({ edited, hasText }: { edited: boolean; hasText: boolean }) {
  const t = useTranslations("Ticket");
  const { pending } = useFormStatus();
  return (
    <div className="flex flex-wrap gap-2">
      <button
        type="submit"
        name="intent"
        value="send"
        disabled={pending || !hasText}
        className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
      >
        {pending ? t("sending") : edited ? t("sendEdited") : t("send")}
      </button>
      <button
        type="submit"
        name="intent"
        value="reject"
        disabled={pending}
        className="rounded-md px-4 py-2 text-sm font-medium text-muted ring-1 ring-border hover:text-foreground disabled:opacity-50"
      >
        {t("reject")}
      </button>
    </div>
  );
}

export function ReviewForm({
  ticketRef,
  locale,
  draft,
  reviewer,
}: {
  ticketRef: string;
  locale: string;
  draft: string | null;
  reviewer: string;
}) {
  const t = useTranslations("Ticket");
  const [state, action] = useActionState<ReviewFormState, FormData>(submitReview, {});
  const [reply, setReply] = useState(draft ?? "");
  const edited = draft !== null && isEdited(draft, reply);

  return (
    <form action={action} className="space-y-3">
      <input type="hidden" name="ticket_ref" value={ticketRef} />
      <input type="hidden" name="locale" value={locale} />
      {draft === null ? <p className="text-sm text-amber-700 dark:text-amber-300">{t("noDraft")}</p> : null}
      <textarea
        name="reply"
        value={reply}
        onChange={(e) => setReply(e.target.value)}
        rows={14}
        aria-label={t("draft")}
        className="w-full rounded-lg border border-border bg-background p-3 font-[inherit] text-sm leading-relaxed focus:outline-2 focus:outline-accent"
      />
      {edited ? <p className="text-xs text-amber-700 dark:text-amber-300">{t("editedHint")}</p> : null}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <label className="text-sm">
          <span className="mb-1 block text-muted">{t("reviewer")}</span>
          <input
            name="reviewer"
            defaultValue={reviewer}
            required
            maxLength={100}
            className="rounded-md border border-border bg-background px-2 py-1.5"
          />
        </label>
        <SubmitButtons edited={edited || draft === null} hasText={reply.trim().length > 0} />
      </div>
      {state.error ? (
        <p role="alert" className="text-sm text-red-600 dark:text-red-400">
          {state.error}
        </p>
      ) : null}
    </form>
  );
}
