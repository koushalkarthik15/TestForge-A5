import { test, expect } from "@playwright/test";
import { openRun } from "./frontend-helpers";

test("compact function detail retains primary outcome and accessible expandable sections", async ({
  page,
}) => {
  test.setTimeout(60000);
  const run = await openRun(page);
  test.skip(!run.functions?.length, "requires function evidence");
  const id = run.functions[0].function_id;
  await page.goto(`/runs/${run.run_id}/functions/${encodeURIComponent(id)}`);
  await expect(
    page.getByText("Loading stored evidence", { exact: true }),
  ).toBeHidden({ timeout: 30000 });
  await expect(page.locator("[data-function-kpis] .kpi")).toHaveCount(4);
  await expect(page.locator("[data-function-verdict]")).toBeVisible();
  await expect(
    page.getByRole("combobox", { name: "Function picker", exact: true }),
  ).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({
    path: test.info().outputPath("compact-function-top.png"),
    fullPage: false,
  });
  const changes = page.locator('details[data-section="changes"]');
  await expect(changes).not.toHaveAttribute("open");
  await page
    .getByRole("combobox", { name: "Page section", exact: true })
    .selectOption("changes");
  await expect(changes).toHaveAttribute("open");
  await expect(changes.locator("summary")).toBeFocused();
  await page.reload();
  await expect(changes).toHaveAttribute("open", { timeout: 30000 });
  await expect(
    page.getByRole("combobox", { name: "Page section", exact: true }),
  ).toHaveValue("changes");
  await page
    .getByRole("combobox", { name: "Page section", exact: true })
    .selectOption("mutants");
  const button = page
    .locator('details[data-section="mutants"] button.evidence-value')
    .first();
  if (await button.count()) {
    await button.click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(button).toBeFocused();
  }
  await page.evaluate(() => document.fonts.ready);
  expect(await page.evaluate(() => document.fonts.check("16px Inter"))).toBe(
    true,
  );
  expect(
    await page.evaluate(() => document.fonts.check('14px "JetBrains Mono"')),
  ).toBe(true);
  await page.screenshot({
    path: test.info().outputPath("redesigned-function.png"),
    fullPage: true,
  });
});

test("replay setup sends selected backend and keeps stored provenance visible", async ({
  page,
}) => {
  test.setTimeout(60000);
  const envelope = (data: unknown) =>
    JSON.stringify({
      schema_v: 1,
      run_id: null,
      run_directory: null,
      available: true,
      data,
      error: null,
    });
  await page.route("**/api/targets", (route) =>
    route.fulfill({
      contentType: "application/json",
      body: envelope({
        "Controlled backend fixture": [
          {
            function_id: "sample.py::f",
            eligible: true,
            default_mutation_backend: "cosmic-ray",
            replay_backends: [
              {
                name: "cosmic-ray",
                version: "8.7.0",
                available: true,
                reason: "Configured recording",
              },
              {
                name: "mutmut",
                version: "3.8.1",
                available: false,
                reason: "Compatible replay recording is unavailable.",
              },
              {
                name: "inhouse",
                version: "1.0.0",
                available: true,
                reason: "Configured recording",
              },
            ],
          },
        ],
      }),
    }),
  );
  const run = await openRun(page);
  let submitted: Record<string, unknown> = {};
  await page.route("**/api/runs", (route) => {
    if (route.request().method() !== "POST") return route.continue();
    submitted = route.request().postDataJSON();
    return route.fulfill({
      status: 202,
      contentType: "application/json",
      body: envelope({ job_id: "controlled-backend", status: "queued" }),
    });
  });
  await page.route("**/api/jobs/controlled-backend", (route) =>
    route.fulfill({
      contentType: "application/json",
      body: envelope({
        status: "completed",
        mode: "replay",
        run_id: run.run_id,
      }),
    }),
  );
  await page
    .locator(".sidebar")
    .getByRole("link", { name: "Risk ranking", exact: true })
    .click();
  await page
    .getByRole("combobox", { name: "Configured target", exact: true })
    .selectOption("Controlled backend fixture");
  const backend = page.getByRole("combobox", {
    name: "Replay mutation backend",
    exact: true,
  });
  await expect(backend.locator('option[value="mutmut"]')).toHaveJSProperty(
    "disabled",
    true,
  );
  await backend.selectOption("inhouse");
  await page.getByRole("checkbox").first().check();
  await page.getByRole("button", { name: "Start replay", exact: true }).click();
  await expect(
    page.getByRole("link", { name: "Open replay result", exact: true }),
  ).toBeVisible({ timeout: 30000 });
  expect(submitted.mutation_backend).toBe("inhouse");
  expect(submitted).not.toHaveProperty("mode");
  await expect(page.locator(".topbar")).toContainText(run.mutation_backend);
});

test("risk dropdown selects recorded factor columns and preserves evidence", async ({ page }) => {
  await openRun(page);
  await page.locator('.sidebar').getByRole('link', { name: 'Risk ranking', exact: true }).click();
  const picker = page.getByRole('combobox', { name: 'Risk function', exact: true });
  await expect(picker).toBeVisible();
  await expect(page.locator('.heat-cell')).toHaveCount(0);
  const options = await picker.locator('option').evaluateAll(nodes => nodes.map(node => (node as HTMLOptionElement).value).filter(Boolean));
  expect(options.length).toBeGreaterThan(1);
  await picker.selectOption(options[0]);
  const panel = page.getByRole('region', { name: 'Function risk factors', exact: true });
  await expect(panel).toBeVisible();
  await expect(panel.getByRole('heading')).toHaveText(options[0]);
  await expect(panel.locator('svg .risk-column')).not.toHaveCount(0);
  await page.getByRole('button', { name: /^Risk score / }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await panel.locator('button[data-evidence-value]').first().click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await picker.selectOption(options[1]);
  await expect(panel.getByRole('heading')).toHaveText(options[1]);
  await picker.selectOption('');
  await expect(panel).toHaveCount(0);
});
