import {test,expect} from '@playwright/test';
import {readFile} from 'node:fs/promises';
import {resolve,join} from 'node:path';
import {percent} from '../lib/data';

test('fresh installed CLI result opens exact stored run and accepted output',async({page})=>{
 test.skip(process.env.TESTFORGE_CLI_HANDOFF!=='1','requires completed real CLI Docker replay');
 const root=resolve(__dirname,'../../artifacts/handoff-check');
 const directory=join(root,'runs/cli-replay-001');
 const run=JSON.parse(await readFile(join(directory,'report.json'),'utf8'));
 const old=JSON.parse(await readFile(join(root,'runs/preserved-replay-copy/report.json'),'utf8'));
 const stdout=await readFile(join(root,'cli-replay.log'),'utf8');
 const runUrl=stdout.match(/^View results: (\S+)$/m)?.[1];expect(runUrl).toBeTruthy();
 expect(runUrl).toBe(`http://127.0.0.1:3000/runs/${run.run_id}`);expect(run.run_id).not.toBe(old.run_id);
 expect(run.mode).toBe('replay');expect(run.network_calls).toBe(0);expect(Object.values(run.invariants).every(Boolean)).toBe(true);
 const issues:string[]=[];page.on('console',m=>{if(['warning','error'].includes(m.type()))issues.push(m.text());});page.on('pageerror',e=>issues.push(e.message));
 const catalog=(await (await page.request.get('/api/runs')).json()).data;
 expect(catalog.map((r:{run_id:string})=>r.run_id)).toEqual(expect.arrayContaining([old.run_id,run.run_id]));
 const served=catalog.find((r:{run_id:string})=>r.run_id===run.run_id);expect(served).toEqual(run);
 await page.goto(runUrl!);await expect(page.getByRole('heading',{name:'Functions',exact:true})).toBeVisible();
 await expect(page.getByText('Replay',{exact:true}).first()).toBeVisible();
 for(const state of run.functions){for(const path of state.accepted_tests)await expect(page.getByRole('button',{name:path,exact:true})).toBeVisible();}
 const downloadPromise=page.waitForEvent('download');await page.getByRole('button',{name:'Download accepted patch',exact:true}).click();
 const download=await downloadPromise;const expectedPatch=await readFile(join(directory,'generated.patch'),'utf8');
 expect(await readFile((await download.path())!,'utf8')).toBe(expectedPatch);
 const patchEnvelope=await (await page.request.get(`/api/runs/${run.run_id}/patch`)).json();expect(patchEnvelope.data).toBe(expectedPatch);expect(patchEnvelope.run_directory).toBe(directory);
 const quality=(await (await page.request.get(`/api/runs/${run.run_id}/quality`)).json()).data;
 expect(quality).toEqual(JSON.parse(await readFile(join(root,'stored-quality.json'),'utf8')));
 const links=[...stdout.matchAll(/^Function: (\S+)$/gm)].map(match=>match[1]);expect(links.length).toBe(run.functions.length);
 for(const state of run.functions){
  const url=`${runUrl}/functions/${encodeURIComponent(state.function_id)}`;expect(links).toContain(url);
  const explanation=(await (await page.request.get(`/api/runs/${run.run_id}/explain?function_id=${encodeURIComponent(state.function_id)}`)).json());
  expect(explanation.run_id).toBe(run.run_id);expect(explanation.run_directory).toBe(directory);
  expect(explanation.data.state.status).toBe(state.status);expect(explanation.data.state.reason_code).toBe(state.reason_code);
  expect(explanation.data.state.accepted_tests).toEqual(state.accepted_tests);
  const stored=quality.find((row:{function_id:string})=>row.function_id===state.function_id);
  expect(stored.current===null).toBe(state.mutation_current===null);
  await page.goto(url);await expect(page.getByRole('heading',{name:state.function_id.split('::')[1],exact:true})).toBeVisible();
  await expect(page.locator('[data-function-kpis]')).toContainText(percent(stored.current?.raw));
  if(state.function_id.endsWith('::calculate_price')){await expect(page.getByText('Stopped at the attempt limit before reaching the target.',{exact:false}).first()).toBeVisible();expect(state.status).toBe('DONE_PARTIAL');}
 }
 expect(issues).toEqual([]);
 await page.screenshot({path:join(root,'handoff-browser.png'),fullPage:true});
});
