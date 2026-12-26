import { test, expect } from '@playwright/test';
import {openRun,view} from './frontend-helpers';

test('stored native evidence is accessible through permitted views',async({page})=>{
 await openRun(page);await view(page,'Risk ranking');
 await expect(page.getByRole('button',{name:'Select this recorded cohort',exact:true})).toBeVisible();
 await view(page,'Functions');await page.getByRole('link',{name:'tax_amount',exact:true}).click();
 await expect(page.getByRole('heading',{name:'tax_amount',exact:true})).toBeVisible();
 await expect(page.getByText('Reached the target on the selected tests.',{exact:false}).first()).toBeVisible();
 await view(page,'Quality');await expect(page.getByText('Suspected equivalents remain survivors',{exact:false})).toBeVisible();
 await view(page,'Comparison');await expect(page.getByText('No method comparison was recorded',{exact:false})).toBeVisible();
});

test('API failure is shown without reporting a zero result', async ({page}) => {
  await page.route('**/api/runs', route => route.fulfill({status:503, contentType:'application/json',body:JSON.stringify({schema_v:1,run_id:null,available:false,data:null,error:{code:'HTTP_503',message:'Controlled API outage'}})}));
  await page.goto('/');
  await expect(page.getByText('Controlled API outage', {exact:false})).toBeVisible();
});
