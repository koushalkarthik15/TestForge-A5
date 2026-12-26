import {test,expect} from '@playwright/test';
import {openRun,view,story} from './frontend-helpers';
import {readFile} from 'node:fs/promises';

test('accepted output download matches the existing stored patch endpoint',async({page})=>{
 const run=await openRun(page);
 await expect(page.getByRole('heading',{name:'Accepted tests',exact:true})).toBeVisible();
 const patch=(await (await page.request.get(`/api/runs/${encodeURIComponent(run.run_id)}/patch`)).json());
 const button=page.getByRole('button',{name:'Download accepted patch',exact:true});
 if(patch.available && typeof patch.data==='string' && patch.data.length){
  const pending=page.waitForEvent('download');await button.click();const download=await pending;
  expect(await readFile((await download.path())!,'utf8')).toBe(patch.data);
 }else{
  await button.click();await expect(page.getByRole('status')).toContainText(patch.available?'No accepted test changes':'unavailable');
 }
});

test('missing aggregate function states do not imply zero accepted tests',async({page})=>{
 // Labelled transport fixture: no saved evidence is modified.
 const response=await (await page.request.get('/api/runs')).json();
 for(const run of response.data)run.functions=[];
 await page.route('**/api/runs',route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(response)}));
 await page.goto(`/runs/${encodeURIComponent(response.data[0].run_id)}`);
 await expect(page.getByText('unavailable: accepted test paths were not recorded for every function.',{exact:true})).toBeVisible();
 await expect(page.getByText('No tests were accepted in this stored run.',{exact:true})).toHaveCount(0);
});

test('C3: specified text token pairs have AA contrast',async({page})=>{
 await page.goto('/');
 const pairs=[['side-text','side'],['side-muted','side'],['side-text','side-active'],['text','page'],['muted','card'],['card','accent'],['accent-link','card'],['accent-link','accent-soft'],['ok-fg','ok-bg'],['warn-fg','warn-bg'],['bad-fg','bad-bg'],['info-fg','info-bg'],['time-fg','time-bg'],['neu-fg','neu-bg'],['add-fg','add-bg'],['del-fg','del-bg'],['hunk-fg','hunk-bg'],['gutter-fg','gutter'],['caught','card'],['missed','card'],['timeout','card'],['not-run','card'],['equivalent','card']];
 const results=await page.evaluate(pairs=>{const css=getComputedStyle(document.documentElement);const l=(token:string)=>{let h=css.getPropertyValue(`--${token}`).trim();if(h.length===4)h='#'+h.slice(1).split('').map(c=>c+c).join('');const c=[1,3,5].map(i=>parseInt(h.slice(i,i+2),16)/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4);return .2126*c[0]+.7152*c[1]+.0722*c[2];};return pairs.map(([a,b])=>({a,b,ratio:(Math.max(l(a),l(b))+.05)/(Math.min(l(a),l(b))+.05)}));},pairs);
 for(const r of results)expect(r.ratio,`${r.a}/${r.b}`).toBeGreaterThanOrEqual(4.5);
});

test('C4/C5/C9/C10/C14: readable evidence controls and plain names on each view',async({page})=>{
 test.setTimeout(180000);
 await page.setViewportSize({width:1280,height:900});await openRun(page);
 for(const name of ['Risk ranking','Existing tests','Run activity','Overview','Quality','Comparison','Functions']){
  await view(page,name);await expect(page.locator('[data-scope]').first()).toBeVisible();
  expect(await page.locator('main pre').count()).toBe(0);
  const codes=await page.locator('h1,h2,[data-stage-name],.kpi-value').allTextContents();expect(codes.join(' ')).not.toMatch(/DONE_|ESCALATE_|REJECT_/);
  const wrapped=await page.locator('[data-evidence-value],.kpi-value').evaluateAll(nodes=>nodes.filter(node=>{const text=node.textContent?.trim()??'';return text.length>0 && text.length<12 && getComputedStyle(node).whiteSpace!=='nowrap';}).map(node=>node.textContent));expect(wrapped).toEqual([]);
  const stray=await page.locator('main').evaluate(main=>{const walker=document.createTreeWalker(main,NodeFilter.SHOW_TEXT);const found:string[]=[];let node:Node|null;while((node=walker.nextNode())){const text=node.textContent?.trim()??'';if(/\d/.test(text) && !node.parentElement?.closest('button,a,code,select,input,th,.stage-dot,.gutter,.mono,.diff,[aria-label="Breadcrumb"]'))found.push(text);}return found;});expect(stray).toEqual([]);
  const values=await page.locator('main [data-evidence-value]').all();for(const value of values){if(!/^[+-]?\d+(?:\.\d+)?%?$/.test((await value.textContent())?.trim()??''))continue;await value.click();await expect(page.getByRole('dialog')).toBeVisible();await page.keyboard.press('Escape');}
 }
});

test('C6/C7/C8/C11/C15: partial verdict, unavailable baseline, evidence and keyboard',async({page})=>{
 test.skip(process.env.TESTFORGE_CONSOLE_AGGREGATE==='1','aggregate humanize report contains no function states; separate humanize generation is checked independently');
 await openRun(page);await story(page);
 if((process.env.TESTFORGE_STORY_FUNCTION ?? 'calculate_price')==='calculate_price'){await expect(page.getByText('Partly done',{exact:true}).first()).toBeVisible();await expect(page.getByText('Stopped at the attempt limit',{exact:true})).toBeVisible();
 await expect(page.getByText('Stopped at the attempt limit before reaching the target.',{exact:false}).first()).toBeVisible();
 await expect(page.getByText('Reached the target on the selected tests.',{exact:true})).toHaveCount(0);
 await expect(page.getByText('No measured pre-bootstrap mutation baseline.',{exact:false})).toBeVisible();
 }else{await expect(page.getByText('Reached the target on the selected tests.',{exact:false}).first()).toBeVisible();}
 await expect(page.locator('[data-function-kpis] .kpi')).toHaveCount(4);
 for(const card of await page.locator('[data-function-kpis] .kpi').all()){await card.click();await expect(page.getByRole('dialog')).toBeVisible();await expect(page.getByRole('dialog').locator('code').last()).toContainText('--run');await page.keyboard.press('Escape');await expect(card).toBeFocused();}
 const unreachable=await page.locator('main button,main a[href],main input,main select').evaluateAll(nodes=>nodes.filter(node=>!node.matches(':disabled') && (node as HTMLElement).tabIndex<0).map(node=>node.outerHTML));expect(unreachable).toEqual([]);
 await page.keyboard.press('Tab');expect(await page.evaluate(()=>document.activeElement?.matches('button,a,input,select,summary'))).toBe(true);
 for(const sentence of await page.locator('.summary p>.evidence-value').all()){await sentence.click();await expect(page.getByRole('dialog')).toBeVisible();await page.keyboard.press('Escape');}
 await page.evaluate(()=>window.scrollTo(0,0));
 await page.screenshot({path:test.info().outputPath('function-story.png'),fullPage:true});
 if((process.env.TESTFORGE_STORY_FUNCTION ?? 'calculate_price')==='calculate_price')await expect(page.getByText('Source edits are not allowed.',{exact:false})).toBeVisible();
});

test('C13: replay mode preserves zero provider requests and recorded logical calls',async({page})=>{
 const run=await openRun(page);test.skip(run.mode!=='replay','requires saved replay evidence; rerun suite against replay root');
 await expect(page.getByText('Replay',{exact:true}).first()).toBeVisible();expect(run.network_calls).toBe(0);
 await view(page,'Overview');await expect(page.getByText('Provider requests:',{exact:false}).first()).toBeVisible();
 const counters=page.locator('[data-scope]').first();await expect(counters).toContainText('0');
});

test('C16: diff and mutant status tokens match specification',async({page})=>{
 test.skip(process.env.TESTFORGE_CONSOLE_AGGREGATE==='1' || process.env.TESTFORGE_STORY_FUNCTION==='ordinal','this saved case has no generated diff; checked on demo evidence');await openRun(page);await story(page);
 await expect(page.locator('.diff-row.add').first()).toHaveCSS('background-color','rgb(218, 251, 225)');
 await expect(page.locator('.diff-row.del').first()).toHaveCSS('background-color','rgb(255, 235, 233)');
 await expect(page.locator('.diff-hunk').first()).toHaveCSS('background-color','rgb(238, 230, 216)');
 await expect(page.locator('.diff-header').first()).toHaveCSS('background-color','rgb(245, 242, 233)');
 for(const [status,word,color] of [['KILLED','Caught','rgb(21, 128, 61)'],['SUSPECTED_EQUIVALENT','Possibly equivalent','rgb(180, 83, 9)'],['NOT_COVERED','Not run by tests','rgb(101, 95, 84)']]){const rows=page.locator(`.mutant-${status}`);if(await rows.count()){await expect(rows.first()).toContainText(word);await expect(rows.first()).toHaveCSS('color',color);}else{test.info().annotations.push({type:'scope',description:`${status} has no stored records in this case; mapping covered by unit fixture`});}}
});

test('schema mismatch is explicit; unavailable API never becomes zero',async({page})=>{
 await page.route('**/api/runs',route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({schema_v:99,data:[],available:true})}));
 await page.goto('/');await expect(page.getByText('Stored schema 99 is not supported by this dashboard.',{exact:false})).toBeVisible();
 await expect(page.getByText('0',{exact:true})).toHaveCount(0);
});

test('browser Back keeps the selected view',async({page})=>{
 await openRun(page);await view(page,'Risk ranking');const option=page.getByRole('checkbox').first();if(await option.count())await option.check();await view(page,'Overview');await page.goBack();
 await expect(page.getByRole('heading',{name:'Risk ranking',exact:true})).toBeVisible();
 await expect(page.locator('.sidebar').getByRole('link',{name:'Risk ranking',exact:true})).toHaveAttribute('aria-current','page');
 if(await page.getByRole('checkbox').count())await expect(page.getByRole('checkbox').first()).toBeChecked();
});

test('controlled replay UI controller shows polled counters without a live-mode field',async({page})=>{
 const envelope=(data:unknown)=>JSON.stringify({schema_v:1,run_id:null,run_directory:null,available:true,data,error:null});
 await page.route('**/api/targets',route=>route.fulfill({status:200,contentType:'application/json',body:envelope({'Controlled UI fixture':[{function_id:'controlled.py::f',eligible:true,exclusion:null}]})}));
 const run=await openRun(page);let submitted:Record<string,unknown>={};let polls=0;
 await page.route('**/api/runs',route=>{if(route.request().method()!=='POST')return route.continue();submitted=route.request().postDataJSON();return route.fulfill({status:202,contentType:'application/json',body:envelope({job_id:'controlled-ui-only',status:'queued'})});});
 await page.route('**/api/jobs/controlled-ui-only',route=>route.fulfill({status:200,contentType:'application/json',body:envelope(++polls===1?{status:'running',mode:'replay',progress:{counters:{llm_calls:3}}}:{status:'completed',mode:'replay',run_id:run.run_id})}));
 await view(page,'Risk ranking');await page.getByRole('combobox',{name:'Configured target',exact:true}).selectOption('Controlled UI fixture');await page.getByRole('checkbox').first().check();await page.getByRole('button',{name:'Start replay',exact:true}).click();
 const job=page.locator('section').filter({has:page.getByRole('heading',{name:'Replay job',exact:true})});await expect(job.getByRole('button',{name:'3',exact:true})).toBeVisible();
 await expect(page.getByRole('link',{name:'Open replay result',exact:true})).toBeVisible();expect(submitted).not.toHaveProperty('mode');expect(submitted.target).toBe('Controlled UI fixture');expect(polls).toBeGreaterThanOrEqual(2);
});

test('stored activity feed opens real event evidence on demand',async({page})=>{
 test.skip(process.env.TESTFORGE_CONSOLE_AGGREGATE==='1','aggregate has no function event trails');
 const errors:string[]=[];page.on('pageerror',error=>errors.push(error.message));
 await openRun(page);await view(page,'Run activity');await page.getByRole('button',{name:'Load stored event feed',exact:true}).click();
 await expect(page.getByRole('columnheader',{name:'event label',exact:true})).toBeVisible();
 await expect(page.getByRole('button',{name:'run finished',exact:true}).first()).toBeVisible();
 await page.getByRole('button',{name:'run finished',exact:true}).first().click();await expect(page.getByRole('dialog')).toBeVisible();await page.keyboard.press('Escape');expect(errors).toEqual([]);
});
