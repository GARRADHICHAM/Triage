import { expect, test } from "@playwright/test";

test("dashboard shows KPIs, interactive charts and a data table", async ({ page }) => {
  await page.goto("/en/dashboard");

  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
  for (const kpi of ["Tickets received", "Auto-resolution", "First response (median)", "Cost per ticket"]) {
    await expect(page.getByText(kpi, { exact: true })).toBeVisible();
  }

  const chart = page.getByRole("img", { name: "Tickets per day" });
  const box = await chart.boundingBox();
  await page.mouse.move(box!.x + box!.width * 0.5, box!.y + box!.height * 0.5);
  await expect(page.getByRole("tooltip")).toContainText("Received");

  await page.getByText("View data").first().click();
  await expect(page.getByRole("columnheader", { name: "Replied" })).toBeVisible();
});

test("the period selector changes the window", async ({ page }) => {
  await page.goto("/fr/dashboard");
  await page.getByRole("link", { name: "7 jours" }).click();

  await expect(page).toHaveURL(/days=7/);
  await expect(page.getByText("Tickets reçus sur les 7 derniers jours.")).toBeVisible();
  await expect(page.getByRole("link", { name: "7 jours" })).toHaveAttribute("aria-current", "true");
});
