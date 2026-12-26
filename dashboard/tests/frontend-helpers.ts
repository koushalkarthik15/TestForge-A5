import { expect, type Page } from "@playwright/test";
export async function openRun(page: Page) {
  const response = await page.request.get("/api/runs");
  expect(response.ok()).toBe(true);
  const envelope = await response.json();
  expect(envelope.schema_v).toBe(1);
  const run = envelope.data[0];
  expect(run).toBeTruthy();
  await page.goto(`/runs/${encodeURIComponent(run.run_id)}`);
  await expect(
    page.getByRole("heading", { name: "Functions", exact: true }),
  ).toBeVisible({ timeout: 30_000 });
  return run;
}
export async function view(page: Page, name: string) {
  await page
    .locator(".sidebar")
    .getByRole("link", { name, exact: true })
    .click();
  await expect(page.getByRole("heading", { name, exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await expandDetails(page);
}
export async function story(page: Page) {
  await view(page, "Functions");
  const link = page.getByRole("link", {
    name: process.env.TESTFORGE_STORY_FUNCTION ?? "calculate_price",
    exact: true,
  });
  await link.click();
  await expect(
    page.getByRole("heading", {
      name: (process.env.TESTFORGE_STORY_FUNCTION ?? "calculate_price")
        .split(".")
        .at(-1),
      exact: true,
    }),
  ).toBeVisible({ timeout: 30_000 });
  await expandDetails(page);
}

async function expandDetails(page: Page) {
  for (const section of await page.locator("details[data-disclosure]").all()) {
    if ((await section.getAttribute("open")) === null)
      await section.locator("summary").click();
  }
}
