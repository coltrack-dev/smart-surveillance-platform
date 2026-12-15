import assert from 'node:assert/strict'
import { readFileSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright'

const origin = process.env.PHASE426B_BROWSER_ORIGIN ?? 'https://browser.phase426b.test'
const issuer = `${origin}/realms/streaming`
const tenantId = '776a1197-d333-4a5a-bcbd-2fb7463b1406'
const owner = JSON.parse(readFileSync(process.env.PHASE426B_OWNER_CREDENTIAL_FILE ?? '/tmp/phase426b-owner-credentials.json', 'utf8'))
const requireExistingFixture = process.env.PHASE426B_REQUIRE_EXISTING_FIXTURE === 'true'
assert.ok(['https://browser.phase426b.test', 'https://video.tatarinovlabs.com'].includes(origin), 'browser origin must be the established private or public demo origin')
const activeMarker = process.env.PHASE426B_ACTIVE_MARKER ?? '/tmp/phase426b-playback-active'
const statuses = []
const sessionStatuses = []
const hlsStatuses = []
const uiTenantResponses = []
let audience = []
let tokenIssuer = ''
let tokenUsername = ''
let tokenEmail = ''
let pkceObserved = false
let freshLoginShown = false
let protectedPlaylistPath = ''
let accessToken = ''
let tokenSubject = ''
process.env.HOME = '/tmp/phase426b-browser-home'

function pathOf(rawUrl) {
  return new URL(rawUrl).pathname
}

const browser = await chromium.launch({
  headless: true,
  args: origin === 'https://browser.phase426b.test' ? ['--host-resolver-rules=MAP browser.phase426b.test 192.168.50.39'] : [],
  env: { ...process.env, HOME: '/tmp/phase426b-browser-home' },
})
let page

try {
  const context = await browser.newContext({ ignoreHTTPSErrors: false })
  page = await context.newPage()
  page.on('request', request => {
    const requestUrl = new URL(request.url())
    if (requestUrl.pathname === '/realms/streaming/protocol/openid-connect/auth') {
      pkceObserved = requestUrl.searchParams.get('response_type') === 'code'
        && requestUrl.searchParams.get('client_id') === 'streaming-vue'
        && requestUrl.searchParams.get('redirect_uri') === `${origin}/`
        && requestUrl.searchParams.get('code_challenge_method') === 'S256'
    }
    const path = pathOf(request.url())
    const method = request.method()
    if (path.startsWith('/api/')) {
      void request.allHeaders().then(headers => {
        const bearer = headers.authorization?.replace(/^Bearer\s+/i, '')
        if (!bearer || audience.length) return
        const payload = JSON.parse(Buffer.from(bearer.split('.')[1], 'base64url').toString('utf8'))
        accessToken = bearer
        tokenIssuer = payload.iss ?? ''
        tokenUsername = payload.preferred_username ?? ''
        tokenEmail = payload.email ?? ''
        tokenSubject = payload.sub ?? ''
        audience = Array.isArray(payload.aud) ? payload.aud : [payload.aud].filter(Boolean)
      }).catch(() => undefined)
    }
  })
  page.on('response', response => {
    const path = pathOf(response.url())
    const method = response.request().method()
    if (path.startsWith('/api/v1/')) statuses.push({ method, path, status: response.status() })
    if (method === 'GET' && ['/api/v1/organizations', '/api/v1/identity/me/memberships'].includes(path)) {
      void response.json().then(body => uiTenantResponses.push({ path, status: response.status(), body })).catch(() => undefined)
    }
    if (/^\/api\/playback\/[^/]+\/session$/.test(path)) {
      sessionStatuses.push({ method, status: response.status() })
    }
    if (path.startsWith('/broadcast-play/')) {
      hlsStatuses.push({ path, status: response.status() })
      if (!protectedPlaylistPath && path.endsWith('.m3u8') && response.status() === 200) protectedPlaylistPath = path
    }
  })

  await page.goto(`${origin}/app`, { waitUntil: 'domcontentloaded' })
  await page.waitForFunction(() => document.querySelector('#username') || document.querySelector('#org-select'), undefined, { timeout: 15_000 }).catch(async () => {
    const title = await page.title()
    const body = (await page.locator('body').innerText().catch(() => '')).replace(/\s+/g, ' ').slice(0, 180)
    const url = new URL(page.url())
    throw new Error(`browser entry did not reach Keycloak or SPA: protocol=${url.protocol} host=${url.host} path=${url.pathname} title=${title} page=${body}`)
  })
  freshLoginShown = await page.locator('#username').count() > 0
  if (freshLoginShown) {
    await page.locator('#username').fill(owner.username)
    await page.locator('#password').fill(owner.password)
    await page.locator('#kc-login').click()
  }
  await page.locator('#org-select').waitFor({ state: 'visible', timeout: 60_000 })
  assert.ok(freshLoginShown, 'browser context did not execute a fresh login')
  assert.ok(pkceObserved, 'authorization request did not use Code Flow with PKCE S256 and exact redirect URI')
  await page.waitForFunction(tenant =>
    [...document.querySelectorAll('#org-select option')].some(option => option.value === tenant),
  tenantId, { timeout: 30_000 }).catch(() => undefined)
  const tenantOptions = await page.locator('#org-select option').evaluateAll(options => options.map(option => ({ value: option.value, text: option.textContent?.trim() })))
  if (!tenantOptions.some(option => option.value === tenantId)) {
    for (let attempt = 0; !accessToken && attempt < 20; attempt++) await page.waitForTimeout(100)
    const membershipDiagnostic = await page.evaluate(async ({ token, tenant }) => {
      const headers = { Authorization: `Bearer ${token}`, 'X-Tenant-ID': tenant }
      const [meResponse, membershipsResponse, organizationsResponse, organizationResponse] = await Promise.all([
        fetch('/api/v1/identity/me', { headers, cache: 'no-store' }),
        fetch('/api/v1/identity/me/memberships', { headers, cache: 'no-store' }),
        fetch('/api/v1/organizations', { headers, cache: 'no-store' }),
        fetch(`/api/v1/organizations/${tenant}`, { headers, cache: 'no-store' }),
      ])
      const me = meResponse.ok ? await meResponse.json() : null
      const memberships = membershipsResponse.ok ? await membershipsResponse.json() : []
      const organizations = organizationsResponse.ok ? await organizationsResponse.json() : []
      return {
        statuses: [meResponse.status, membershipsResponse.status, organizationsResponse.status, organizationResponse.status],
        identity: me ? { id: me.id, issuer: me.issuer } : null,
        memberships: memberships.map(item => ({ tenantId: item.tenantId, role: item.role })),
        organizations: organizations.map(item => ({ id: item.id, name: item.name })),
      }
    }, { token: accessToken, tenant: tenantId })
    console.log(JSON.stringify({ result: 'BLOCKED', tenantOptions, uiTenantResponses, identityClaim: { present: Boolean(accessToken), issuer: tokenIssuer, audience, subject: tokenSubject, email: tokenEmail, expectedEmail: `${owner.username}@phase426b.test`, username: tokenUsername, expectedUsername: owner.username, ownerStateId: owner.id, subjectMatchesOwner: tokenSubject === owner.id }, membershipDiagnostic }))
    throw new Error('expected staging tenant is not returned by the authenticated membership workflow')
  }
  await page.locator('#org-select').selectOption(tenantId)
  await page.getByText('OWNER', { exact: true }).waitFor({ state: 'visible' })
  await page.getByRole('link', { name: /Cameras/ }).first().click()
  await page.getByRole('heading', { name: 'Cameras', exact: true }).waitFor({ state: 'visible' })

  const discovery = await page.evaluate(async path => {
    const response = await fetch(path, { cache: 'no-store' })
    return { status: response.status, body: await response.json() }
  }, '/realms/streaming/.well-known/openid-configuration')
  assert.equal(discovery.status, 200)
  assert.equal(discovery.body.issuer, issuer)

  const cameraName = 'Phase426b browser playback fixture'
  const cameraRow = page.getByRole('row').filter({ hasText: cameraName })
  if (await cameraRow.count() === 0) {
    assert.ok(!requireExistingFixture, 'read-only public playback requires the existing Camera fixture')
    await page.getByLabel('Camera name').fill(cameraName)
    await page.getByLabel('RTSP URL').fill('rtsp://rtsp-fixture-auth:8554/testsrc')
    const cameraCreate = page.waitForResponse(response =>
      pathOf(response.url()) === '/api/v1/cameras' && response.request().method() === 'POST')
    await page.getByRole('button', { name: 'Add camera', exact: true }).click()
    assert.equal((await cameraCreate).status(), 201)
    await page.getByRole('status').filter({ hasText: 'Camera added.' }).waitFor({ state: 'visible' })
  }

  await page.getByRole('link', { name: /Broadcasts/ }).first().click()
  await page.locator('.saas-topbar h1').filter({ hasText: 'Broadcasts' }).waitFor({ state: 'visible' })
  await page.getByLabel('Camera').selectOption({ label: cameraName })
  await page.getByLabel('Visibility').first().selectOption('PRIVATE')
  let broadcastCard = page.locator('.broadcast-card').filter({ hasText: cameraName }).first()
  if (await broadcastCard.count() === 0) {
    assert.ok(!requireExistingFixture, 'read-only public playback requires the existing PRIVATE Broadcast fixture')
    const broadcastCreate = page.waitForResponse(response =>
      pathOf(response.url()) === '/api/v1/broadcasts' && response.request().method() === 'POST')
    await page.getByRole('button', { name: 'Create broadcast', exact: true }).click()
    assert.equal((await broadcastCreate).status(), 201)
    await page.getByRole('status').filter({ hasText: 'Broadcast saved.' }).waitFor({ state: 'visible' })
    broadcastCard = page.locator('.broadcast-card').filter({ hasText: cameraName }).first()
  }
  await broadcastCard.waitFor({ state: 'visible' })
  let enabledResponseStatus = 200
  if (await broadcastCard.getByRole('button', { name: 'Enable', exact: true }).count()) {
    assert.ok(!requireExistingFixture, 'read-only public playback requires the existing Broadcast to be enabled')
    const enabledResponse = page.waitForResponse(response =>
      /\/api\/v1\/broadcasts\/[^/]+\/enabled$/.test(pathOf(response.url())))
    await broadcastCard.getByRole('button', { name: 'Enable', exact: true }).click()
    enabledResponseStatus = (await enabledResponse).status()
  }
  assert.equal(enabledResponseStatus, 200)
  await broadcastCard.getByText('LIVE', { exact: true }).waitFor({ state: 'visible' })

  const watch = broadcastCard.locator('a', { hasText: 'Open watch page' }).first()
  const watchHref = await watch.getAttribute('href')
  assert.ok(watchHref?.startsWith('/watch/'))
  await page.goto(new URL(watchHref, origin).toString(), { waitUntil: 'domcontentloaded' })
  const video = page.locator('video')
  await video.waitFor({ state: 'visible', timeout: 60_000 })
  await video.evaluate(element => { element.muted = true; void element.play() })
  await page.waitForFunction(() => {
    const element = document.querySelector('video')
    return element && element.readyState >= 2 && element.videoWidth > 0 && element.videoHeight > 0
      && element.getVideoPlaybackQuality().totalVideoFrames >= 10
  }, undefined, { timeout: 90_000 })
  const initial = await video.evaluate(element => ({ width: element.videoWidth, height: element.videoHeight, time: element.currentTime, frames: element.getVideoPlaybackQuality().totalVideoFrames }))
  writeFileSync(activeMarker, `${Date.now()}\n`, { mode: 0o600 })
  await page.waitForTimeout(60_000)
  const final = await video.evaluate(element => ({ width: element.videoWidth, height: element.videoHeight, time: element.currentTime, frames: element.getVideoPlaybackQuality().totalVideoFrames }))
  assert.ok(final.width > 0 && final.height > 0)
  assert.ok(final.time - initial.time >= 55, 'decoded media currentTime did not advance for a full minute')
  assert.ok(final.frames > initial.frames + 100)
  assert.ok(sessionStatuses.filter(item => item.method === 'POST' && item.status === 200).length >= 2,
    'viewer session did not renew during playback')
  assert.ok(hlsStatuses.some(item => item.status === 200 && item.path.endsWith('.m3u8')))
  assert.ok(hlsStatuses.some(item => item.status === 200 && /\.(ts|m4s)$/.test(item.path)))
  for (let attempt = 0; audience.length === 0 && attempt < 10; attempt++) await page.waitForTimeout(100)
  assert.equal(tokenIssuer, issuer)
  assert.ok(audience.includes('streaming-api'))

  const invalidGrantStatus = await page.evaluate(async path =>
    (await fetch(`${path}?token=phase426b-invalid-grant`, { cache: 'no-store', referrerPolicy: 'no-referrer' })).status,
  protectedPlaylistPath)
  assert.equal(invalidGrantStatus, 401)

  const viewerReleaseResponse = page.waitForResponse(response =>
    pathOf(response.url()).startsWith('/api/playback/')
    && pathOf(response.url()).endsWith('/session')
    && response.request().method() === 'DELETE', { timeout: 15_000 })
  await page.evaluate(() => {
    history.pushState({}, '', '/app')
    window.dispatchEvent(new PopStateEvent('popstate', { state: history.state }))
  })
  await page.locator('#org-select').waitFor({ state: 'visible', timeout: 15_000 })
  const releaseResponse = await viewerReleaseResponse
  assert.equal(releaseResponse.status(), 204)
  const deleteSeen = sessionStatuses.some(item => item.method === 'DELETE' && item.status === 204)

  const anonymousStatus = await page.evaluate(async () => (await fetch('/api/v1/cameras', { cache: 'no-store' })).status)
  const forbiddenMediaStatus = await page.evaluate(async () => (await fetch('/hls/testsrc/index.m3u8', { cache: 'no-store' })).status)
  assert.equal(anonymousStatus, 401)
  assert.equal(forbiddenMediaStatus, 404)
  assert.ok(deleteSeen, 'viewer session was not released on player shutdown')
  assert.ok(statuses.some(item => item.method === 'GET' && item.path === '/api/v1/cameras' && item.status === 200))

  console.log(JSON.stringify({
    result: 'PASS', issuer: discovery.body.issuer, audience: 'streaming-api',
    freshLogin: true, authorizationCodePkceS256: true, redirectUri: `${origin}/`,
    cameraCollection: 'authenticated 200', stagingCamera: 'registered and reused', privateBroadcast: 'enabled and reused',
    fixtureMode: requireExistingFixture ? 'read-only existing fixture' : 'existing two-host acceptance behavior',
    broadcastEnabled: 200, decodedVideo: final, playbackSeconds: Math.round(final.time - initial.time),
    viewerSessionRenewals: sessionStatuses.filter(item => item.method === 'POST' && item.status === 200).length - 1,
    viewerSessionReleased: deleteSeen, invalidGrant: invalidGrantStatus,
    anonymousCameraApi: anonymousStatus, directMediaRoute: forbiddenMediaStatus,
  }))
} catch (error) {
  const videoState = await page.locator('video').evaluate(element => ({
    readyState: element.readyState, networkState: element.networkState,
    width: element.videoWidth, height: element.videoHeight, currentTime: element.currentTime,
    errorCode: element.error?.code ?? null,
  })).catch(() => null)
  const protectedHlsSummary = hlsStatuses.reduce((summary, item) => {
    summary.statuses[item.status] = (summary.statuses[item.status] ?? 0) + 1
    if (item.status === 200 && item.path.endsWith('.m3u8')) summary.playlist200++
    if (item.status === 200 && /\.(ts|m4s)$/.test(item.path)) summary.segment200++
    return summary
  }, { statuses: {}, playlist200: 0, segment200: 0 })
  console.log(JSON.stringify({ result: 'FAILED', error: String(error).split('\n')[0], videoState,
    viewerSessionStatuses: sessionStatuses, protectedHlsSummary }))
  throw error
} finally {
  await browser.close()
}
