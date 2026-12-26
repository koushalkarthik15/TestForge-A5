import {test, expect} from '@playwright/test';
import {readFileSync} from 'node:fs';
import {join} from 'node:path';
import {openRun,view} from './frontend-helpers';

test('real UI selection starts the recorded three-target Docker replay', async ({page}) => {
  test.skip(process.env.TESTFORGE_NATIVE_UI !== '1', 'opt-in real Docker replay');
  test.setTimeout(900000);
  const reference = process.env.TESTFORGE_NATIVE_REFERENCE;
  if (!reference) throw new Error('A recorded reference directory is required');
  const original = JSON.parse(readFileSync(join(reference, 'report.json'), 'utf8'));
  await openRun(page);
  await view(page,'Risk ranking');
  await page.getByRole('combobox',{name:'Configured target',exact:true}).selectOption({index:1});
  for (const id of original.selected_function_ids) {
    await page.getByRole('checkbox', {name:id, exact:true}).check();
  }
  const [response] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/api/runs') && response.request().method() === 'POST'),
    page.getByRole('button', {name:'Start replay', exact:true}).click(),
  ]);
  expect(response.status()).toBe(202);
  const started = (await response.json()).data;
  let observedProgress = false;
  let job;
  const deadline = Date.now() + 850000;
  do {
    job = (await (await page.request.get(`/api/jobs/${started.job_id}`)).json()).data;
    if (job.progress?.functions?.length) observedProgress = true;
    if (job.status === 'failed') throw new Error(`Native replay failed: ${job.error}`);
    if (job.status === 'completed') break;
    await page.waitForTimeout(1500);
  } while (Date.now() < deadline);
  expect(job.status).toBe('completed');
  expect(observedProgress).toBe(true);
  const result = await (await page.request.get(`/api/runs/${job.run_id}/progress`)).json();
  expect(result.data.network_calls).toBe(0);
  expect(Object.values(result.data.invariants).every(Boolean)).toBe(true);
  const stable = (run: typeof original) => run.functions.map((state: Record<string, unknown>) => ({
    function_id:state.function_id, status:state.status, reason_code:state.reason_code,
    accepted_tests:state.accepted_tests,
  }));
  expect(stable(result.data)).toEqual(stable(original));
  const patch = await (await page.request.get(`/api/runs/${job.run_id}/patch`)).json();
  expect(patch.data).toBe(readFileSync(join(reference, 'generated.patch'), 'utf8'));
  await page.getByRole('link',{name:'Open replay result',exact:true}).click();
  await view(page,'Quality');
  await expect(page.getByRole('heading',{name:'Mutation health',exact:true}).first()).toBeVisible();
});
