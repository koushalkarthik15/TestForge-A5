import { test, expect } from "@playwright/test";
import { openRun, view, story } from "./frontend-helpers";
test("C1/C2: no development warnings across routes, views and the saved story", async ({
  page,
}) => {
  test.setTimeout(120_000);
  const warnings: string[] = [];
  page.on("console", (m) => {
    if (["warning", "error"].includes(m.type())) warnings.push(m.text());
  });
  page.on("pageerror", (e) => warnings.push(e.message));
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "TestForge", exact: true }),
  ).toBeVisible();
  await openRun(page);
  for (const name of [
    "Risk ranking",
    "Existing tests",
    "Run activity",
    "Overview",
    "Quality",
    "Comparison",
    "Functions",
  ])
    await view(page, name);
  if (process.env.TESTFORGE_CONSOLE_AGGREGATE === "1")
    await expect(
      page.getByText(
        "This stored comparison has no top-level function states.",
        { exact: false },
      ),
    ).toBeVisible();
  else await story(page);
  await page
    .getByRole("link", { name: "Method and limits", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Method and limits", exact: true }),
  ).toBeVisible();
  expect(warnings).toEqual([]);
});
