import { expect, test } from "@playwright/test";

test("language switch keeps the user on the same page", async ({ page }) => {
  await page.goto("/en/review");
  await expect(page.getByRole("heading", { name: "Review queue" })).toBeVisible();

  await page.getByRole("link", { name: "fr", exact: true }).click();

  await expect(page).toHaveURL(/\/fr\/review/);
  await expect(page.getByRole("heading", { name: "File de revue" })).toBeVisible();
});

test("a reviewer approves the draft unchanged", async ({ page }) => {
  await page.goto("/en/review");
  const first = page.locator("tbody a").first();
  const ref = (await first.textContent())!.trim();
  await first.click();

  await expect(page.getByRole("heading", { name: ref })).toBeVisible();
  const draft = page.getByRole("textbox", { name: "Draft reply" });
  await expect(draft).not.toBeEmpty();
  await page.getByLabel("Your name").fill("e2e-reviewer");
  await page.getByRole("button", { name: "Send reply", exact: true }).click();

  await expect(page).toHaveURL(new RegExp(`/en/review\\?done=${ref}`));
  await expect(page.getByRole("status")).toContainText(ref);
  await expect(page.locator("tbody")).not.toContainText(ref);

  await page.goto(`/en/tickets/${ref}`);
  await expect(page.getByText("Reply sent")).toBeVisible();
  await expect(page.getByText("approve · e2e-reviewer")).toBeVisible();
});

test("editing the draft sends the reviewer's text", async ({ page }) => {
  await page.goto("/en/review");
  const first = page.locator("tbody a").first();
  const ref = (await first.textContent())!.trim();
  await first.click();

  const draft = page.getByRole("textbox", { name: "Draft reply" });
  await draft.fill("Hello,\n\nThis reply was written by a human reviewer.\n\nLumen customer service");
  await expect(page.getByText("You edited the draft")).toBeVisible();
  await page.getByLabel("Your name").fill("e2e-reviewer");
  await page.getByRole("button", { name: "Send edited reply" }).click();

  await expect(page).toHaveURL(new RegExp(`done=${ref}`));
  await page.goto(`/en/tickets/${ref}`);
  await expect(page.getByText("written by a human reviewer")).toBeVisible();
  await expect(page.getByText("edit · e2e-reviewer")).toBeVisible();
});

test("an unknown ticket shows a not-found message", async ({ page }) => {
  // The shell is streamed first (Partial Prerendering), so the message renders in place.
  await page.goto("/en/tickets/TKT-DOES-NOT-EXIST");
  await expect(page.getByText("Ticket not found.")).toBeVisible();
});
