import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { chromium } from 'playwright-core';

// This test writes cases. Always start a disposable ledger instead of using the operator's backend.
const dir = await mkdtemp(join(tmpdir(), 'aeai-payment-ui-'));
const python = process.env.PYTHON || 'python3';
const server = spawn(
  python,
  [
    '-m',
    'uvicorn',
    'aeai_os.api.app:create_app',
    '--factory',
    '--host',
    '127.0.0.1',
    '--port',
    '0',
    '--no-access-log',
  ],
  {
    cwd: dir,
    env: {
      PATH: process.env.PATH,
      HOME: process.env.HOME,
      PYTHONPATH: resolve('../src'),
      AEAI_ENV: 'local',
      AEAI_AUTH_MODE: 'local',
      AEAI_RUN_REPOSITORY_BACKEND: 'memory',
      AEAI_PAYMENT_DB_PATH: join(dir, 'payments.db'),
      AEAI_LLM_ENABLED: 'false',
    },
  },
);
let browser;
try {
  const url = await new Promise((ok, fail) => {
    let log = '';
    const timer = setTimeout(() => fail(new Error('Backend startup timed out. ' + log)), 30000);
    server.once('error', (err) => {
      clearTimeout(timer);
      fail(err);
    });
    server.once('exit', () => {
      clearTimeout(timer);
      fail(new Error(log));
    });
    server.stderr.on('data', (chunk) => {
      log += chunk;
      const found = log.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/);
      if (found) {
        clearTimeout(timer);
        ok(found[1]);
      }
    });
  });
  browser = await chromium.launch({ channel: 'chrome' });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1080 } });
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('response', (r) => {
    if (r.status() >= 500) errors.push(r.url());
  });
  page.setDefaultTimeout(9000);
  const button = (name) => page.getByRole('button', { name, exact: true });
  const dialog = page.getByRole('dialog');
  const register = page.getByRole('region', { name: 'Savings register' });
  const evidence = page.getByRole('table', { name: 'Payment evidence' });
  const capture = async (name) => {
    await page.evaluate(() => document.fonts.ready);
    await page.waitForLoadState('networkidle');
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert.ok(await evidence.evaluate((e) => e.scrollWidth <= e.parentElement.clientWidth + 1));
    if (process.env.AEAI_UI_SCREENSHOTS)
      await page.screenshot({ path: join(process.env.AEAI_UI_SCREENSHOTS, name + '.png'), fullPage: true });
  };
  async function upload() {
    await button('Import payments').click();
    await dialog.locator('input[type=file]').setInputFiles('public/payment-review-example.csv');
    await button('Import and compare').click();
    await dialog.waitFor({ state: 'hidden' });
  }
  async function save(note, confirm = 'Save decision') {
    await dialog.getByLabel('Review notes').fill(note);
    await button(confirm).click();
    await dialog.waitFor({ state: 'hidden' });
  }
  await page.goto(url + '/app/payment-review');
  const sample = page.getByRole('link', { name: 'Download example CSV' });
  await sample.waitFor();
  const template = await page.request.get(new URL(await sample.getAttribute('href'), url).href);
  assert.equal(await template.text(), await readFile('public/payment-review-example.csv', 'utf8'));
  await upload();
  await page.getByRole('status').filter({ hasText: '2 new cases' }).waitFor();
  await button('Dismiss import result').click();
  await page.locator('.ap-list button').filter({ hasText: 'Harbor Supply' }).click();
  await evidence.getByText('INV-1042', { exact: true }).waitFor();
  await evidence.getByText('INV1042', { exact: true }).waitFor();
  await register.locator('.ap-possible').getByText('USD 1,000.00').waitFor();
  await register.locator('.ap-possible').getByText('EUR 425.80').waitFor();
  await capture('payment-review');
  await button('Refer to finance').click();
  await dialog.getByLabel('Assignee').fill('Finance');
  await save('Same supplier and normalized reference.');
  await button('Add evidence').click();
  await dialog.getByLabel('Evidence reference').fill('V-908');
  await save('Cancellation confirmed in the bank batch.');
  await register.locator('.ap-pending').getByText('USD 1,000.00').waitFor();
  await register.locator('.ap-prevented').getByText('USD 0.00').waitFor();
  await button('Verify USD 1,000.00 prevented').click();
  await save('Checked voucher V-908.', 'Confirm verification');
  await register.locator('.ap-prevented').getByText('USD 1,000.00').waitFor();
  await upload();
  await page.getByText('Already imported').waitFor();
  await page.getByText('1 open · 2 total').waitFor();
  await page.reload();
  await page.getByLabel('Filter by currency').selectOption('USD');
  await register.locator('.ap-prevented').getByText('USD 1,000.00').waitFor();
  await evidence.getByText('P-02').waitFor();
  assert.equal(await page.locator('.ap-list button').count(), 1);
  const download = page.waitForEvent('download');
  await button('Export verified CSV').click();
  const file = await download;
  const csv = await readFile(await file.path(), 'utf8');
  assert.equal(csv.trim().split('\n').length, 2);
  assert.match(csv, /,prevented,USD,1000\.00,V-908,/);
  await file.delete();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForFunction(() => document.querySelector('.sidebar').getBoundingClientRect().right <= 0);
  await page.getByLabel('Filter by currency').selectOption('EUR');
  await evidence.getByText('P-04').waitFor();
  await capture('payment-review-mobile');
  await button('Mark as separate bills').click();
  await save('Different underlying services confirmed.');
  await page.getByText('0 open · 2 total').waitFor();
  await button('Reopen review').click();
  await save('New source documentation received.');
  await page.getByText('1 open · 2 total').waitFor();
  await page.getByText(/Review history \(/).click();
  await page.getByText('New source documentation received.').waitFor();
  assert.deepEqual(errors, []);
  console.log(
    'Payment review passed at 1440px and 390px, including evidence, verification, replay and export.',
  );
} finally {
  await browser?.close();
  if (server.pid && server.exitCode === null) {
    const stopped = once(server, 'exit');
    server.kill('SIGTERM');
    await stopped;
  }
  await rm(dir, { recursive: true, force: true });
}
