import { test, expect } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';

test('fresh CLI runs expose matching saved results and readiness evidence', async ({ page }) => {
  test.skip(process.env.TESTFORGE_R4_HANDOFF !== '1', 'requires completed R4 CLI evidence');
  const root = resolve(__dirname, '../../artifacts/r4-handoff-2026-11-11');
  const proof = JSON.parse(await readFile(`${root}/verification.json`, 'utf8'));
  const issues: string[] = [];
  page.on('pageerror', error => issues.push(error.message));
  page.on('console', message => {
    if (['warning', 'error'].includes(message.type())) issues.push(message.text());
  });
  const catalog = (await (await page.request.get('/api/runs')).json()).data;
  for (const name of ['fresh-replay', proof.failed_directory]) {
    const saved = JSON.parse(await readFile(`${root}/runs/${name}/report.json`, 'utf8'));
    const listed = catalog.find((row: {run_id: string}) => row.run_id === saved.run_id);
    expect(listed.status).toBe(saved.status);
    expect(listed.mutation_backend).toBe(saved.mutation_backend);
    expect(listed.mutation_backend_version).toBe(saved.mutation_backend_version);
    expect(listed.network_calls).toBe(0);
    expect(listed.functions).toEqual(saved.functions);
    const response = await page.request.get(`/api/runs/${saved.run_id}/artifacts/${saved.readiness_artifact.slice(9)}`);
    expect(response.ok()).toBe(true);
    const readiness = (await response.json()).data;
    const metrics = await (await page.request.get(`/api/runs/${saved.run_id}/metrics`)).json();
    expect(metrics.run_id).toBe(saved.run_id);
    expect(metrics.run_directory).toBe(`${root}/runs/${name}`);
    const stdout = await readFile(`${root}/${name === 'fresh-replay' ? 'cli.stdout' : proof.failed_stdout}`, 'utf8');
    const printedUrl = stdout.match(/^(?:View results|Results URL \(not verified\)): (\S+)$/m)?.[1];
    expect(printedUrl).toBe(`http://127.0.0.1:3000/runs/${saved.run_id}`);
    await page.goto(`${printedUrl}?view=overview`);
    await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Run setup and selection', exact: true }).click();
    await page.getByRole('button', { name: 'View artifact', exact: true }).click();
    await expect(page.getByText('Artifact content', { exact: true })).toBeVisible();
    if (name.startsWith('blocked-setup')) {
      expect(readiness.status).toBe('blocked');
      await expect(page.getByRole('dialog')).toContainText('python_constraint');
    } else {
      expect(saved.run_id).toBe(proof.replay_run_id);
      expect(readiness.selection.selected_function_ids).toEqual(saved.selected_function_ids);
      expect(saved.functions[0].accepted_tests).toHaveLength(2);
      await page.keyboard.press('Escape');
      for (const state of saved.functions) {
        await page.goto(`/runs/${saved.run_id}/functions/${encodeURIComponent(state.function_id)}`);
        await expect(page.getByRole('heading', { name: 'f', exact: true })).toBeVisible();
        const explanation = (await (await page.request.get(`/api/runs/${saved.run_id}/explain?function_id=${encodeURIComponent(state.function_id)}`)).json()).data;
        expect(explanation.state.status).toBe(state.status);
        expect(explanation.state.reason_code).toBe(state.reason_code);
        expect(explanation.state.accepted_tests).toEqual(state.accepted_tests);
      }
    }
  }
  expect(issues).toEqual([]);
  await page.screenshot({ path: `${root}/browser.png`, fullPage: true });
});
