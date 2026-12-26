import {test, expect} from '@playwright/test';
import {openRun,view} from './frontend-helpers';

test('completed real evaluation renders three compatible five-method groups', async ({page}) => {
  test.skip(process.env.TESTFORGE_EVALUATION_UI !== '1', 'requires completed real evaluation API');
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await openRun(page);
  await view(page,'Comparison');
  await expect(page.getByText('Complete method set', {exact:true})).toHaveCount(3);
  for (const method of ['A', 'B', 'C', 'TF', 'TF-R']) {
    await expect(page.getByRole('button', {name:method, exact:true})).toHaveCount(3);
  }
  await expect(page.getByText('Evidence unavailable for this stored run.', {exact:false})).toHaveCount(0);
  expect(errors).toEqual([]);
});
