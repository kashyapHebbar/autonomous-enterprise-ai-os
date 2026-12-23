import { authenticate } from './account.mjs';
import assert from 'node:assert/strict';
import { chromium } from 'playwright-core';

// All runs and their detail requests stay in this browser context.
const records = Array.from({ length: 13 }, (_, i) => ({
  id: 'run_preview_' + i,
  created_at: new Date(Date.UTC(2026, 0, i + 1)).toISOString(),
  updated_at: new Date(Date.UTC(2026, 0, i + 1)).toISOString(),
  task: 'Review spending ' + i + '\nDetails for review ' + i,
  status: ['failed', 'waiting_for_approval', 'running', 'pending', 'queued'][i] ?? 'completed',
  metadata: { data_source_name: 'Source ' + i },
  dataset_artifact_id: 'file',
  error_summary: i === 0 ? 'Test failure details' : null,
}));
const browser = await chromium.launch({ channel: 'chrome' });
try {
  const page = await browser.newPage();
  const base = new URL('/app/workflows', process.env.AEAI_BACKEND_URL || 'http://127.0.0.1:8000');
  await authenticate(page, base);
  page.setDefaultTimeout(7000);
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  let runs = records;
  await page.route('**/runs', (route) => route.fulfill({ json: runs }));
  await page.route('**/runs/run_preview_*/**', (route) => {
    const path = route.request().url();
    const index = Number(path.split('run_preview_')[1].split('/')[0]);
    const status = records[index].status;
    const json = path.endsWith('graph-nodes')
      ? [{ id: 'analytics', status, agent_type: 'analytics_code' }]
      : [{ id: 'file', type: 'dataset', uri: 'examples/example.csv' }];
    return route.fulfill({ json });
  });
  for (const width of [1366, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(base.href);
    const preview = page.locator('.run-preview');
    const rows = page.locator('.investigation-record');
    const expectRows = async (count) => {
      await page.waitForFunction(
        (n) => document.querySelectorAll('.investigation-record').length === n,
        count,
      );
    };
    await preview.getByText('example.csv').waitFor();
    await expectRows(10);
    await page.getByLabel('Next page').click();
    await expectRows(3);
    await page.getByLabel('Previous page').click();
    await expectRows(10);
    await page.getByRole('button', { name: /Needs attention/ }).click();
    await expectRows(2);
    await preview.getByText('Review approval').waitFor();
    await page.getByRole('button', { name: 'Preview Review spending 0' }).click();
    await preview.getByText('Test failure details').waitFor();
    await page.getByRole('button', { name: /In progress/ }).click();
    await expectRows(3);
    await page.getByLabel('Filter workflow status').selectOption('running');
    await expectRows(1);
    await preview.locator('[data-state=running]').waitFor();
    await page.getByLabel('Filter workflow status').selectOption('all');
    await expectRows(10);
    await page.getByLabel('Sort investigations').selectOption('oldest');
    await rows.first().getByText('Review spending 0', { exact: true }).waitFor();
    const search = page.getByLabel('Search workflows');
    await search.fill('Source 11');
    await expectRows(1);
    assert.match(await rows.first().innerText(), /Review spending 11/);
    await search.fill('run_preview_7');
    assert.match(await rows.first().innerText(), /Review spending 7/);
    await search.fill('no matching item');
    await page.getByText('No matching investigations').waitFor();
    await page.getByText('Clear filters').click();
    await page.getByRole('button', { name: 'Custom setup' }).click();
    await page.getByRole('dialog').getByLabel('Describe your business objective').waitFor();
    await page.keyboard.press('Escape');
    await page.getByRole('dialog').waitFor({ state: 'hidden' });
    await page.getByRole('button', { name: /Sales performance/ }).click();
    assert.match(await page.getByRole('dialog').locator('textarea').inputValue(), /sales performance/i);
    await page.keyboard.press('Escape');
    await page.getByRole('dialog').waitFor({ state: 'hidden' });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
    console.log(width + 'px filters, previews, pagination and launch controls passed');
  }
  runs = [];
  await page.goto(base.href);
  await page.getByText('Your first investigation starts here').waitFor();
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
