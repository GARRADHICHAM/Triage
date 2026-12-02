"use server";

import { cookies } from "next/headers";
import { getTranslations } from "next-intl/server";

import { redirect } from "@/i18n/navigation";
import { ApiError, apiClient, unwrap } from "@/lib/api/client";
import { decideAction } from "@/lib/review";
import { REVIEWER_COOKIE } from "@/lib/reviewer-cookie";

export type ReviewFormState = { error?: string };

/**
 * Submit a review. The action (approve vs. edit) is decided here, on the server, by
 * comparing the submitted text with the draft fetched from the API: a modified client
 * cannot pass an edited reply off as an approval (which would inflate auto-resolution).
 */
export async function submitReview(_: ReviewFormState, form: FormData): Promise<ReviewFormState> {
  const locale = String(form.get("locale") ?? "en");
  const ref = String(form.get("ticket_ref") ?? "");
  const intent = form.get("intent") === "reject" ? "reject" : "send";
  const reply = String(form.get("reply") ?? "");
  const reviewer = String(form.get("reviewer") ?? "").trim();
  const t = await getTranslations({ locale, namespace: "Ticket" });

  if (!reviewer) return { error: t("errors.reviewer") };
  if (intent === "send" && !reply.trim()) return { error: t("errors.empty") };

  try {
    const api = apiClient();
    const detail = unwrap(await api.GET("/v1/tickets/{ticket_ref}", { params: { path: { ticket_ref: ref } } }));
    const draft = (detail.review?.draft as string | null | undefined) ?? null;
    const action = decideAction(intent, draft, reply);
    unwrap(
      await api.POST("/v1/tickets/{ticket_ref}/review", {
        params: { path: { ticket_ref: ref } },
        body: { action, reviewer, reply: action === "edit" ? reply : null },
      }),
    );
  } catch (error) {
    const message = error instanceof ApiError ? error.message : "unexpected error";
    return { error: t("errors.generic", { message }) };
  }

  (await cookies()).set(REVIEWER_COOKIE, reviewer, { httpOnly: true, sameSite: "lax", path: "/", maxAge: 60 * 60 * 24 * 90 });
  redirect({ href: { pathname: "/review", query: { done: ref } }, locale });
  return {};
}
