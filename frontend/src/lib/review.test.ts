import { describe, expect, it } from "vitest";

import { decideAction, formatAge, humanize, isEdited, sortQueue } from "./review";

describe("sortQueue", () => {
  it("puts the most urgent first, then the oldest", () => {
    const items = [
      { id: "a", priority: "p3", created_at: "2026-11-30T08:00:00Z" },
      { id: "b", priority: "p1", created_at: "2026-11-30T10:00:00Z" },
      { id: "c", priority: "p1", created_at: "2026-11-30T09:00:00Z" },
      { id: "d", priority: null, created_at: "2026-11-30T07:00:00Z" },
      { id: "e", priority: "p2", created_at: "2026-11-30T11:00:00Z" },
    ];
    expect(sortQueue(items).map((i) => i.id)).toEqual(["c", "b", "e", "a", "d"]);
  });

  it("does not mutate its input", () => {
    const items = [
      { priority: "p3", created_at: "2026-11-30T08:00:00Z" },
      { priority: "p1", created_at: "2026-11-30T08:00:00Z" },
    ];
    sortQueue(items);
    expect(items[0].priority).toBe("p3");
  });
});

describe("decideAction", () => {
  it("approves an untouched draft, ignoring whitespace and line endings", () => {
    expect(decideAction("send", "Hello,\nyour order…", "  Hello,\r\nyour order…\n")).toBe("approve");
  });

  it("edits when the text changed or there was no draft", () => {
    expect(decideAction("send", "Hello", "Hello Jane")).toBe("edit");
    expect(decideAction("send", null, "Hello")).toBe("edit");
  });

  it("rejects regardless of the text", () => {
    expect(decideAction("reject", "Hello", "Hello")).toBe("reject");
  });

  it("detects edits", () => {
    expect(isEdited("a", "a ")).toBe(false);
    expect(isEdited("a", "b")).toBe(true);
    expect(isEdited(undefined, "")).toBe(false);
  });
});

describe("formatting", () => {
  const now = new Date("2026-11-30T12:00:00Z");

  it("formats ages compactly", () => {
    expect(formatAge("2026-11-30T11:15:00Z", now)).toBe("45m");
    expect(formatAge("2026-11-30T02:00:00Z", now)).toBe("10h");
    expect(formatAge("2026-11-26T12:00:00Z", now)).toBe("4d");
    expect(formatAge("2026-11-30T13:00:00Z", now)).toBe("0m");
  });

  it("humanizes snake_case values", () => {
    expect(humanize("track_order")).toBe("Track order");
    expect(humanize(null)).toBe("—");
  });
});
