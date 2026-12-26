import {test,expect} from '@playwright/test';

const runId='c9a529ab-79c1-444a-95e4-abcb72d8107a';
const functionId='src/isodate/duration.py::Duration.totimedelta';

test('saved isodate stages, measurements and stored summary retain evidence',async({page})=>{
 test.skip(process.env.TESTFORGE_PRESENTATION_REPAIR!=='1','requires the saved isodate replay');
 const issues:string[]=[];
 page.on('console',message=>{if(['warning','error'].includes(message.type()))issues.push(message.text());});
 page.on('pageerror',error=>issues.push(error.message));
 await page.goto(`/runs/${runId}/functions/${encodeURIComponent(functionId)}`);
 await expect(page.getByRole('heading',{name:'totimedelta',exact:true})).toBeVisible();
 await expect(page.locator('.stage')).toHaveCount(8);
 for(const stage of await page.locator('.stage').all()){
  await expect(stage).not.toContainText('Not measured');
  await expect(stage.locator('.pill')).toContainText('Done');
 }
 await expect(page.getByText('Feedback used in accepted retry',{exact:true})).toBeVisible();
 await expect(page.locator('[data-ai-summary]')).toContainText('AI-selected evidence summary');
 const evidence=page.locator('[data-ai-summary] button.evidence-value').first();
 await evidence.click();await expect(page.getByRole('dialog')).toBeVisible();
 await page.keyboard.press('Escape');await expect(evidence).toBeFocused();
 for(const view of ['functions','overview','baseline','quality']){
  await page.goto(`/runs/${runId}?view=${view}`);
  await expect(page.getByRole('heading',{level:1})).toBeVisible();
  await expect(page.locator('main')).not.toContainText('Not measured');
 }
 await page.goto(`/runs/${runId}?view=risk`);
 await expect(page.getByRole('heading',{name:'Risk ranking',exact:true})).toBeVisible();
 await expect(page.getByRole('button',{name:'Start replay',exact:true})).toBeDisabled();
 await expect(page.getByRole('heading',{name:'Replay a recorded execution',exact:true})).toBeVisible();
 expect(issues).toEqual([]);
});

test('configured browser replay executes the recorded function with its experiment settings',async({page})=>{
 test.skip(process.env.TESTFORGE_NATIVE_REPLAY_CONTROL!=='1','requires explicit native replay approval and configured Docker target');
 test.setTimeout(360000);
 await page.goto(`/runs/${runId}?view=risk`);
 await expect(page.getByRole('heading',{name:'Risk ranking',exact:true})).toBeVisible();
 await page.getByRole('combobox',{name:'Configured target',exact:true}).selectOption('demo');
 await page.getByRole('button',{name:'Select recorded functions',exact:true}).click();
 expect(await page.getByRole('checkbox',{checked:true}).count()).toBe(1);
 const submitted=page.waitForResponse(response=>response.url().endsWith('/api/runs') && response.request().method()==='POST');
 await page.getByRole('button',{name:'Start replay',exact:true}).click();
 const response=await submitted;expect(response.status()).toBe(202);
 const job=(await response.json()).data;
 await expect(page.getByRole('link',{name:'Open replay result',exact:true})).toBeVisible({timeout:300000});
 const result=(await (await page.request.get(`/api/jobs/${job.job_id}`)).json()).data;
 expect(result.status).toBe('completed');
 await page.getByRole('link',{name:'Open replay result',exact:true}).click();
 await expect(page.getByRole('heading',{name:'Functions',exact:true})).toBeVisible();
 const runs=(await (await page.request.get('/api/runs')).json()).data;
 const replay=runs.find((row:{run_id:string})=>row.run_id===result.run_id);
 expect(replay.mode).toBe('replay');expect(replay.network_calls).toBe(0);
 expect(replay.effective_config.tau).toBe(.85);
 expect(replay.functions[0].status).toBe('DONE_TARGET_MET');
 expect(Object.values(replay.invariants).every(Boolean)).toBe(true);
 await page.screenshot({path:test.info().outputPath('browser-started-replay.png'),fullPage:true});
});

test('unsupported story versions remain explicit',async({page})=>{
 test.skip(process.env.TESTFORGE_PRESENTATION_REPAIR!=='1','requires saved isodate evidence');
 await page.route('**/api/runs/*/explain?*',async route=>{
  const response=await route.fetch();const envelope=await response.json();
  envelope.data.story.schema_v=99;
  await route.fulfill({response,json:envelope});
 });
 await page.goto(`/runs/${runId}/functions/${encodeURIComponent(functionId)}`);
 await expect(page.getByText('Unsupported story projection schema.',{exact:false})).toBeVisible();
 for(const stage of await page.locator('.stage').all())await expect(stage).toContainText('Not measured');
});
