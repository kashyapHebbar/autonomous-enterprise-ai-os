import { authenticate } from './account.mjs';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { chromium } from 'playwright-core';

const base = new URL('/app/', process.env.AEAI_BACKEND_URL || 'http://127.0.0.1:8000');
const browser = await chromium.launch({ channel: 'chrome' });
const errors = [];
try {
  const page = await browser.newPage();
  await authenticate(page, base);
  page.setDefaultTimeout(10000);
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('response', (response) => {
    if (response.status() >= 500) errors.push(response.status() + ' ' + response.url());
  });
  const routes = [
    '',
    'workflows',
    'data',
    'data/explore',
    'artifacts',
    'intelligence',
    'visualizations',
    'analyst',
    'compare',
    'monitoring',
    'operations',
    'scale',
    'investigations',
    'payment-review',
    'usage',
    'settings',
    'governance',
    'observability',
  ];
  const runs = await page.request.get(new URL('/runs', base).href);
  assert.ok(runs.ok(), 'Local API unavailable');
  const records = await runs.json();
  const [latest] = records;
  const completed = records.find((run) => run.status === 'completed');
  if (latest) routes.push('workflows/' + encodeURIComponent(latest.id));
  for (const [width, height, theme] of [
    [1440, 930, 'dark'],
    [390, 844, 'light'],
  ]) {
    await page.setViewportSize({ width, height });
    for (const path of routes) {
      await page.goto(new URL(path, base).href);
      await page.locator('.page h1').first().waitFor();
      await page.locator('html[data-theme="' + theme + '"]').waitFor();
      assert.equal(new URL(page.url()).pathname, base.pathname + path);
      await page.evaluate(() => document.fonts.ready);
      // A page heading can render before API-backed dropdowns and tables.
      await page.waitForLoadState('networkidle');
      assert.ok(
        await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
        path + ' overflows at ' + width,
      );
    }
    console.log(routes.length + ' routes passed at ' + width + 'px in ' + theme + ' mode');
    await page.goto(base.href);
    if (latest) {
      await page.getByRole('button', { name: '12 months' }).click();
      await page.getByRole('button', { name: 'Show activity table' }).click();
      assert.equal(await page.locator('.activity-report tbody tr').count(), 12);
      await page.getByRole('button', { name: 'Show activity chart' }).click();
      await page.locator('.activity-report .recharts-surface, .activity-empty').first().waitFor();
    }
    const question = page.getByLabel('Investigation question');
    await question.fill('Which vendors account for most of our spending?');
    await question.press('Enter');
    await page.getByRole('heading', { name: 'Which data should we analyze?' }).waitFor();
    await page.getByRole('button', { name: 'Continue' }).click();
    await page
      .getByRole('dialog')
      .getByText('Which vendors account for most of our spending?', { exact: true })
      .waitFor();
    await page.keyboard.press('Escape');
    await page.getByRole('dialog').waitFor({ state: 'hidden' });
    assert.ok((await question.inputValue()).startsWith('Which vendors'));
    await page.getByRole('button', { name: 'Sales performance', exact: true }).click();
    assert.match(await page.getByRole('dialog').locator('textarea').inputValue(), /sales performance/i);
    await page.getByRole('button', { name: 'Continue' }).click();
    await page.getByRole('button', { name: 'Continue' }).click();
    await page.getByRole('button', { name: 'Start investigation' }).waitFor();
    await page.keyboard.press('Escape');
    await page.getByRole('dialog').waitFor({ state: 'hidden' });
    await page.getByLabel('Search workspace', { exact: true }).click();
    await page.getByLabel('Search pages and workflows').fill('review cases');
    await page.keyboard.press('Enter');
    await page.waitForURL('**/investigations');
    if (theme === 'dark') {
      await page.getByLabel('Switch to light mode').click();
      await page.locator('html[data-theme=light]').waitFor();
    } else {
      await page.getByLabel('Open navigation').click();
      await page.getByRole('link', { name: 'Overview', exact: true }).click();
      await page.locator('.summary-item').nth(2).click();
      assert.equal(await page.getByLabel('Filter workflow status').inputValue(), 'attention');
    }
  }
  await page.goto(new URL('settings', base).href);
  const motion = page.getByRole('switch', { name: /Interface animations/ });
  await motion.uncheck();
  await page.reload();
  await page.locator('html[data-motion=disabled]').waitFor();
  assert.equal(await motion.isChecked(), false);
  await motion.check();
  await page.goto(new URL('monitoring', base).href);
  await page.getByRole('button', { name: 'New monitor' }).click();
  const path = page.getByPlaceholder('s3://approved-bucket/path/data.csv');
  await path.pressSequentially('s3://example/data.csv');
  assert.equal(await path.inputValue(), 's3://example/data.csv');
  const skip = page.getByLabel('Skip unchanged files');
  await skip.uncheck();
  assert.equal(await skip.isChecked(), false);
  await page.getByLabel('Frequency').selectOption('weekly');
  assert.equal(await page.getByLabel('Frequency').inputValue(), 'weekly');
  if (completed) {
    await page.goto(new URL('visualizations?run=' + encodeURIComponent(completed.id), base).href);
    await page.locator('.vz-chart-grid, .vz-empty, .empty-state, .error-box').first().waitFor();
    const card = page.locator('.vz-card').first();
    if (await card.count()) {
      await card.locator('.vz-chart-area svg').first().waitFor();
      const chartType = card.locator('select');
      if ((await chartType.locator('option').count()) > 1) await chartType.selectOption({ index: 1 });
      await card.getByTitle('View table').click();
      await card.locator('table tbody tr').first().waitFor();
      await card.getByTitle('View graph').click();
      await card.getByTitle('Expand chart').click();
      await page.getByRole('dialog').locator('svg.recharts-surface, svg[role=img]').first().waitFor();
      await page.keyboard.press('Escape');
      await page.getByRole('dialog').waitFor({ state: 'hidden' });
      for (const type of ['CSV', 'SVG', 'PNG']) {
        const downloading = page.waitForEvent('download').catch((error) => {
          throw new Error(type + ' export failed', { cause: error });
        });
        await card.getByRole('button', { name: type, exact: true }).click();
        const file = await downloading;
        assert.equal(await file.failure(), null);
        assert.ok(file.suggestedFilename().endsWith('.' + type.toLowerCase()));
        const bytes = await readFile(await file.path());
        if (type === 'PNG') assert.equal(bytes.subarray(0, 8).toString('hex'), '89504e470d0a1a0a');
        if (type === 'SVG') assert.match(bytes.toString(), /^<svg/);
        if (type === 'CSV') assert.match(bytes.toString(), /"name","value"/);
        await file.delete();
      }
      console.log('Chart controls, dialog, table and CSV/SVG/PNG exports passed');
    }
  }
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
