import assert from 'node:assert/strict'
import { chromium } from 'playwright'

const port = Number(process.env.PHASE37B_EDGE_PORT ?? 28443)
const username = process.env.PHASE37B_OIDC_USERNAME
const password = process.env.PHASE37B_OIDC_PASSWORD
assert.ok(username && password, 'synthetic OIDC credentials are required')

const origin = `https://watch.example.invalid:${port}`
const issuer = `https://id.example.invalid:${port}/realms/streaming`
const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROMIUM_PATH || '/home/tatarino/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
  args: [
    '--no-sandbox',
    '--host-resolver-rules=MAP watch.example.invalid 127.0.0.1,MAP api.example.invalid 127.0.0.1,MAP id.example.invalid 127.0.0.1',
  ],
})

try {
  const context = await browser.newContext({ ignoreHTTPSErrors: true })
  const page = await context.newPage()
  const authUrls = []
  const failedRequests = []
  const failedResponses = []
  page.on('request', request => {
    if (request.url().includes('/protocol/openid-connect/')) authUrls.push(request.url())
  })
  page.on('requestfailed', request => {
    failedRequests.push({ path: new URL(request.url()).pathname, failure: request.failure()?.errorText })
  })
  page.on('response', response => {
    if (response.status() >= 400) failedResponses.push({
      path: new URL(response.url()).pathname, status: response.status(),
    })
  })

  const discoveryResponse = await page.goto(`${issuer}/.well-known/openid-configuration`, { waitUntil: 'domcontentloaded' })
  assert.equal(discoveryResponse.status(), 200)
  const discovery = JSON.parse(await page.locator('body').innerText())
  assert.equal(discovery.issuer, issuer, 'Keycloak issuer must match the browser-visible HTTPS issuer')

  await page.goto(`${origin}/app`, { waitUntil: 'domcontentloaded' })
  await page.locator('#username').waitFor({ timeout: 30_000 })
  assert.match(page.url(), /id\.example\.invalid/)
  await page.locator('#username').fill(username)
  await page.locator('#password').fill(password)
  await page.locator('#kc-login').click()
  try {
    await page.waitForURL(url => url.origin === origin && url.pathname.startsWith('/app'), { timeout: 30_000 })
  } catch {
    throw new Error(JSON.stringify({
      currentPage: new URL(page.url()).pathname,
      title: await page.title(),
      pageText: (await page.locator('body').innerText()).slice(0, 500),
      failedRequests, failedResponses,
    }))
  }
  assert.ok(authUrls.some(url => url.includes('code_challenge_method=S256')),
    'browser login must use Authorization Code + PKCE S256')

  const localStorage = await page.evaluate(() => Object.keys(window.localStorage))
  assert.equal(localStorage.some(key => /token|credential|secret/i.test(key)), false,
    'OIDC credentials must not be persisted in localStorage')
  const identityCookies = (await context.cookies()).filter(cookie => cookie.domain.includes('id.example.invalid'))
  assert.ok(identityCookies.length > 0, 'Keycloak must establish its browser session cookies')
  assert.ok(identityCookies.every(cookie => cookie.secure), 'Keycloak cookies must be Secure behind HTTPS')
  assert.ok(identityCookies.every(cookie => ['Lax', 'Strict', 'None'].includes(cookie.sameSite)),
    'Keycloak cookies must expose a recognized SameSite policy')
  console.log(JSON.stringify({
    result: 'PASS',
    checks: ['browser OIDC login through TLS edge', 'HTTPS issuer consistency',
      'registered redirect return', 'PKCE S256', 'Secure Keycloak cookies',
      'Keycloak SameSite cookie policy', 'no credential-bearing localStorage'],
    cookiePolicy: identityCookies.map(({ name, secure, sameSite }) => ({ name, secure, sameSite })),
  }))
  await context.close()
} finally {
  await browser.close()
}
