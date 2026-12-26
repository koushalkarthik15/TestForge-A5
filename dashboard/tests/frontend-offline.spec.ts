import { test, expect } from "@playwright/test";
import { openRun, view, story } from "./frontend-helpers";
test("C12: cold replay pages use real localhost evidence without external network", async ({
  browser,
  baseURL,
}) => {
  test.setTimeout(120_000);
  const context = await browser.newContext({
    serviceWorkers: "block",
    baseURL,
  });
  const page = await context.newPage();
  const blocked: string[] = [];
  await context.route("**/*", (route) => {
    const r = route.request();
    if (
      new URL(r.url()).origin === new URL(baseURL!).origin &&
      r.method() === "GET"
    )
      return route.continue();
    blocked.push(r.url());
    return route.abort("internetdisconnected");
  });
  try {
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
    if (process.env.TESTFORGE_CONSOLE_AGGREGATE !== "1") await story(page);
    await page
      .getByRole("link", { name: "Method and limits", exact: true })
      .click();
    await expect(
      page.getByRole("heading", { name: "Method and limits", exact: true }),
    ).toBeVisible();
    expect(blocked).toEqual([]);
  } finally {
    await context.close();
  }
});
