import assert from 'node:assert/strict'
import { chmodSync, lstatSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { randomBytes } from 'node:crypto'
import { chromium } from 'playwright'

const origin = 'https://browser.phase426b.test'
const issuer = `${origin}/realms/streaming`
const clientId = 'streaming-vue'
const redirectUri = `${origin}/`
const tenantId = '776a1197-d333-4a5a-bcbd-2fb7463b1406'
const browserAddress = process.env.PHASE426B_BROWSER_ADDRESS ?? '127.0.0.1'
const credentialFile = process.env.PHASE426B_OWNER_CREDENTIAL_FILE ?? '/tmp/phase426b-owner-credentials.json'
const tokenFile = process.env.PHASE426B_SMOKE_TOKEN_FILE ?? '/tmp/phase426b-playback-smoke-token.json'
const credentialStat = lstatSync(credentialFile)
assert.ok(credentialStat.isFile() && (credentialStat.mode & 0o777) === 0o600,
  'owner credential file must be a regular mode-0600 file')
const owner = JSON.parse(readFileSync(credentialFile, 'utf8'))
const pendingRequests = []
let pkceObserved = false
let freshLoginShown = false
let tokenResponse
let authorizationRequest
assert.ok(['127.0.0.1', '192.168.50.39'].includes(browserAddress), 'browser address must be iMac loopback or the accepted VMware Edge')

const launchOptions = {
  headless: true,
  args: [
    `--host-resolver-rules=MAP browser.phase426b.test ${browserAddress}`,
    '--proxy-bypass-list=<-loopback>',
  ],
  env: { ...process.env, HOME: process.env.PHASE426B_BROWSER_HOME ?? '/tmp/phase426b-browser-home' },
}
const proxyServer = process.env.PHASE426B_SOCKS_PROXY ?? 'socks4://127.0.0.1:1080'
if (proxyServer !== 'none') launchOptions.proxy = { server: proxyServer }
const browser = await chromium.launch(launchOptions)

try {
  const context = await browser.newContext({ ignoreHTTPSErrors: false })
  const page = await context.newPage()
  page.on('request', request => {
    const url = new URL(request.url())
    if (url.pathname !== '/realms/streaming/protocol/openid-connect/auth') return
    authorizationRequest = {
      clientId: url.searchParams.get('client_id'),
      redirectUri: url.searchParams.get('redirect_uri'),
      responseType: url.searchParams.get('response_type'),
      codeChallengeMethod: url.searchParams.get('code_challenge_method'),
      codeChallengePresent: Boolean(url.searchParams.get('code_challenge')),
    }
    pkceObserved = url.searchParams.get('response_type') === 'code'
      && url.searchParams.get('client_id') === clientId
      && url.searchParams.get('redirect_uri') === redirectUri
      && url.searchParams.get('code_challenge_method') === 'S256'
      && Boolean(url.searchParams.get('code_challenge'))
  })
  page.on('response', response => {
    const url = new URL(response.url())
    if (url.pathname !== '/realms/streaming/protocol/openid-connect/token') return
    pendingRequests.push(response.json().then(body => { tokenResponse = body }).catch(() => undefined))
  })

  await page.goto(`${origin}/app`, { waitUntil: 'domcontentloaded' })
  await page.locator('#username').waitFor({ state: 'visible', timeout: 20_000 })
  freshLoginShown = true
  await page.locator('#username').fill(owner.username)
  await page.locator('#password').fill(owner.password)
  await page.locator('#kc-login').click()
  await page.locator('#org-select').waitFor({ state: 'visible', timeout: 60_000 })
  assert.ok(freshLoginShown)
  assert.ok(pkceObserved, 'login did not use Authorization Code with PKCE S256 and the exact callback')
  await Promise.all(pendingRequests)

  const accessToken = tokenResponse?.access_token
  const refreshToken = tokenResponse?.refresh_token
  assert.equal(typeof accessToken, 'string')
  assert.equal(typeof refreshToken, 'string', 'authorization-code exchange did not return a refresh token')
  const claims = JSON.parse(Buffer.from(accessToken.split('.')[1], 'base64url').toString('utf8'))
  const audience = Array.isArray(claims.aud) ? claims.aud : [claims.aud].filter(Boolean)
  assert.equal(claims.iss, issuer)
  assert.ok(audience.includes('streaming-api'))
  assert.ok(Number.isInteger(claims.exp) && claims.exp > Math.floor(Date.now() / 1000) + 60)

  const apiStatus = await page.evaluate(async ({ token, tenant }) => {
    const headers = { Authorization: `Bearer ${token}`, 'X-Tenant-ID': tenant }
    const [membershipResponse, cameraResponse] = await Promise.all([
      fetch('/api/v1/identity/me/memberships', {
        headers: { Authorization: `Bearer ${token}` },
        cache: 'no-store',
      }),
      fetch('/api/v1/cameras', {
        headers,
        cache: 'no-store',
      }),
    ])
    const memberships = membershipResponse.ok ? await membershipResponse.json() : []
    const cameraPage = cameraResponse.ok ? await cameraResponse.json() : {}
    const cameras = Array.isArray(cameraPage) ? cameraPage : (cameraPage.content ?? [])
    return {
      membershipStatus: membershipResponse.status,
      memberships: memberships.map(item => ({ tenantId: item.tenantId, role: item.role, status: item.status })),
      cameraStatus: cameraResponse.status,
      cameras: cameras.map(item => ({ id: item.id, tenantId: item.tenantId, cameraNumber: item.cameraNumber, name: item.name })),
    }
  }, { token: accessToken, tenant: tenantId })
  assert.equal(apiStatus.cameraStatus, 200, 'authenticated Camera API request failed')
  assert.equal(apiStatus.membershipStatus, 200, 'authenticated membership request failed')
  assert.ok(apiStatus.memberships.some(item => item.tenantId === tenantId && item.role === 'OWNER' && item.status === 'ACTIVE'))

  const temporaryFile = `${tokenFile}.${randomBytes(8).toString('hex')}.tmp`
  writeFileSync(temporaryFile, JSON.stringify({
    access_token: accessToken,
    refresh_token: refreshToken,
    client_id: clientId,
    issuer,
    expires_at: claims.exp,
  }) + '\n', { mode: 0o600, flag: 'wx' })
  chmodSync(temporaryFile, 0o600)
  renameSync(temporaryFile, tokenFile)
  chmodSync(tokenFile, 0o600)

  console.log(JSON.stringify({
    result: 'PASS',
    flow: 'Authorization Code + PKCE S256',
    authorizationRequest,
    pkceObserved,
    issuer: claims.iss,
    audience,
    membershipStatus: apiStatus.membershipStatus,
    memberships: apiStatus.memberships,
    cameraApiStatus: apiStatus.cameraStatus,
    cameras: apiStatus.cameras,
    expiresInSeconds: claims.exp - Math.floor(Date.now() / 1000),
    tokenFileMode: '0600',
  }))
} catch (error) {
  console.error(JSON.stringify({ result: 'FAILED', error: String(error).split('\n')[0] }))
  process.exitCode = 1
} finally {
  await browser.close()
}
