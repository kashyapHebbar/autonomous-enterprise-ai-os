// A dedicated test account is required when testing a session-enabled server.
export async function authenticate(page, base) {
  const mode = await page.request.get(new URL('/auth/mode', base).href);
  if ((await mode.json()).mode !== 'session') return;
  const { AEAI_TEST_USERNAME: username, AEAI_TEST_PASSWORD: password } = process.env;
  if (!username || !password)
    throw new Error('Set AEAI_TEST_USERNAME and AEAI_TEST_PASSWORD for a local test account.');
  const response = await page.request.post(new URL('/auth/login', base).href, {
    headers: { 'X-AEAI-Client': 'workspace' },
    data: { username, password },
  });
  if (!response.ok()) throw new Error('Test login failed: ' + response.status());
}
