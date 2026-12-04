import assert from 'node:assert/strict'
import { chmodSync, readFileSync, writeFileSync } from 'node:fs'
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
  const tokenFile = process.env.PHASE37B_OIDC_TOKEN_FILE
  let capturedAccessToken = false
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
    if (tokenFile && response.url().includes('/protocol/openid-connect/token')) {
      response.json().then(body => {
        if (typeof body.access_token === 'string' && body.access_token.length > 0) {
          const tokens = {
            access_token: body.access_token,
            refresh_token: body.refresh_token,
            expires_at: Math.floor(Date.now() / 1000) + Number(body.expires_in ?? 0),
          }
          writeFileSync(tokenFile, JSON.stringify(tokens) + '\n', { mode: 0o600 })
          chmodSync(tokenFile, 0o600)
          capturedAccessToken = true
        }
      }).catch(() => {})
    }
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
  if (tokenFile) {
    const tokenDeadline = Date.now() + 5000
    while (!capturedAccessToken && Date.now() < tokenDeadline) {
      await new Promise(resolve => setTimeout(resolve, 50))
    }
    assert.ok(capturedAccessToken, 'OIDC access token must be captured into the protected smoke file')
  }
  const tenantId = process.env.PHASE37F_TENANT_ID
  const broadcastPublicId = process.env.PHASE37F_BROADCAST_PUBLIC_ID
  const internalCredentialFile = process.env.PHASE37F_INTERNAL_CREDENTIALS_FILE
  let browserPlayback = null
  if (tokenFile && tenantId && broadcastPublicId) {
    const tokens = JSON.parse(readFileSync(tokenFile, 'utf8'))
    const internalCredentials = internalCredentialFile
      ? JSON.parse(readFileSync(internalCredentialFile, 'utf8'))
      : []
    const apiOrigin = `https://api.example.invalid:${port}`
    browserPlayback = await page.evaluate(async ({ apiOrigin, tenantId, publicId, accessToken }) => {
      const requestUrls = []
      const request = async (url, options = {}) => {
        requestUrls.push(url)
        return fetch(url, { cache: 'no-store', referrerPolicy: 'no-referrer', ...options })
      }
      const sessionUrl = `${apiOrigin}/api/playback/${publicId}/session`
      const headers = {
        Authorization: `Bearer ${accessToken}`,
        'Content-Type': 'application/json',
        'X-Tenant-ID': tenantId,
      }
      const bytes = crypto.getRandomValues(new Uint8Array(32))
      const credential = btoa(String.fromCharCode(...bytes))
        .replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '')
      const admission = await request(sessionUrl, {
        method: 'POST', headers, body: JSON.stringify({ credential }),
      })
      if (!admission.ok) throw new Error(`Browser playback admission returned HTTP ${admission.status}`)
      const admissionBody = await admission.json()
      const masterUrl = new URL(admissionBody.playlistUrl, `${apiOrigin}/`).toString()
      const master = await request(masterUrl)
      const masterText = await master.text()
      const refs = masterText.split(/\r?\n/).map(line => line.trim())
        .filter(line => line && !line.startsWith('#'))
      const mediaRef = refs.find(ref => new URL(ref, masterUrl).pathname.toLowerCase().endsWith('.m3u8'))
      const mediaUrl = mediaRef ? new URL(mediaRef, masterUrl).toString() : null
      const media = mediaUrl ? await request(mediaUrl) : null
      const mediaText = media ? await media.text() : ''
      const segmentRef = mediaText.split(/\r?\n/).map(line => line.trim())
        .filter(line => line && !line.startsWith('#'))
        .find(ref => !new URL(ref, mediaUrl).pathname.toLowerCase().endsWith('.m3u8'))
      const segmentUrl = segmentRef ? new URL(segmentRef, mediaUrl).toString() : null
      const segment = segmentUrl ? await request(segmentUrl) : null
      const segmentBytes = segment ? (await segment.arrayBuffer()).byteLength : 0
      const release = await request(sessionUrl, {
        method: 'DELETE', headers, body: JSON.stringify({ credential }),
      })
      return {
        admission: admission.status,
        master: master.status,
        mediaPlaylist: media?.status ?? 0,
        segment: segment?.status ?? 0,
        segmentBytes,
        release: release.status,
        requestUrls,
        admissionBody: JSON.stringify(admissionBody),
        playlists: [masterText, mediaText],
      }
    }, { apiOrigin, tenantId, publicId: broadcastPublicId, accessToken: tokens.access_token })
    assert.equal(browserPlayback.admission, 200, 'browser OIDC token must admit PRIVATE playback')
    assert.equal(browserPlayback.master, 200, 'browser must retrieve the master playlist through TLS')
    assert.equal(browserPlayback.mediaPlaylist, 200, 'browser must retrieve the media playlist through TLS')
    assert.equal(browserPlayback.segment, 200, 'browser must retrieve a media segment through TLS')
    assert.ok(browserPlayback.segmentBytes > 0, 'browser must receive a nonempty media segment')
    assert.ok([200, 204].includes(browserPlayback.release), 'browser playback session must release cleanly')
    const visibleContent = [browserPlayback.admissionBody, ...browserPlayback.requestUrls,
      ...browserPlayback.playlists].join('\n')
    for (const credential of internalCredentials) {
      if (typeof credential === 'string' && credential.length >= 8) {
        assert.equal(visibleContent.includes(credential), false,
          'browser-visible playback must not expose internal media credentials')
      }
    }
    assert.doesNotMatch(visibleContent, /rtsp(s)?:\/\//i,
      'browser-visible playback must not expose RTSP source URIs')
    assert.doesNotMatch(visibleContent, /mediamtx|phase37f-source/i,
      'browser-visible playback must not expose internal media hostnames')
  }
  console.log(JSON.stringify({
    result: 'PASS',
    checks: ['browser OIDC login through TLS edge', 'HTTPS issuer consistency',
      'registered redirect return', 'PKCE S256', 'Secure Keycloak cookies',
      'Keycloak SameSite cookie policy', 'no credential-bearing localStorage'],
    oidcTokenCaptured: capturedAccessToken,
    browserPlayback: browserPlayback ? {
      admission: browserPlayback.admission,
      masterPlaylist: browserPlayback.master,
      mediaPlaylist: browserPlayback.mediaPlaylist,
      segment: browserPlayback.segment,
      segmentBytes: browserPlayback.segmentBytes,
      sessionRelease: browserPlayback.release,
      internalMediaCredentialsExposed: false,
    } : undefined,
    cookiePolicy: identityCookies.map(({ name, secure, sameSite }) => ({ name, secure, sameSite })),
  }))
  await context.close()
} finally {
  await browser.close()
}
