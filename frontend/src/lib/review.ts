/** Pure helpers for the review queue and the review form (unit-tested). */

export type Priority = "p1" | "p2" | "p3";

const PRIORITY_RANK: Record<string, number> = { p1: 0, p2: 1, p3: 2 };

export interface QueueItem {
  priority: string | null;
  created_at: string;
}

/** Most urgent first, then oldest first (first in, first out within a priority). */
export function sortQueue<T extends QueueItem>(items: readonly T[]): T[] {
  return [...items].sort((a, b) => {
    const byPriority = (PRIORITY_RANK[a.priority ?? ""] ?? 3) - (PRIORITY_RANK[b.priority ?? ""] ?? 3);
    return byPriority !== 0 ? byPriority : a.created_at.localeCompare(b.created_at);
  });
}

export type ReviewAction = "approve" | "edit" | "reject";

function normalize(text: string): string {
  return text.replace(/\r\n/g, "\n").trim();
}

/**
 * The reviewer only chooses "send" or "reject": sending the untouched draft is an
 * approval (counts as auto-resolved), sending anything else is an edit.
 */
export function decideAction(
  intent: "send" | "reject",
  draft: string | null | undefined,
  reply: string,
): ReviewAction {
  if (intent === "reject") return "reject";
  if (draft && normalize(draft) === normalize(reply)) return "approve";
  return "edit";
}

export function isEdited(draft: string | null | undefined, reply: string): boolean {
  return normalize(draft ?? "") !== normalize(reply);
}

/** "2h", "3d", "45m": compact age for queue rows. */
export function formatAge(fromIso: string, now: Date = new Date()): string {
  const minutes = Math.max(0, Math.round((now.getTime() - new Date(fromIso).getTime()) / 60_000));
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours}h`;
  return `${Math.round(hours / 24)}d`;
}

/** "track_order" → "Track order" (intents are shown as readable labels). */
export function humanize(value: string | null | undefined): string {
  if (!value) return "—";
  const text = value.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}
