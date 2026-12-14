import assert from 'node:assert/strict'
import { chmodSync, readFileSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright'

const origin = 'https://browser.phase426b.test'
const tenantId = '776a1197-d333-4a5a-bcbd-2fb7463b1406'
const cameraName = 'Phase426b browser playback fixture'
const owner = JSON.parse(readFileSync('/tmp/phase426b-owner-credentials.json', 'utf8'))
const hlsResponses = []
const apiResponses = []
const sessionResponses = []
let resolveSmokeToken
const smokeTokenReady = new Promise(resolve => { resolveSmokeToken = resolve })
process.env.HOME = '/tmp/phase426b-browser-home'

const browser = await chromium.launch({
  headless: true,
  proxy: { server: 'socks4://127.0.0.1:1080' },
  args: ['--host-resolver-rules=MAP browser.phase426b.test 127.0.0.1', '--proxy-bypass-list=<-loopback>'],
  env: { ...process.env, HOME: '/tmp/phase426b-browser-home' },
})
let page
try {
  const context = await browser.newContext({ ignoreHTTPSErrors: false })
  page = await context.newPage()
  page.on('request', request => {
    if (!request.url().includes('/api/v1/') || resolveSmokeToken === null) return
    void request.allHeaders().then(headers => {
      const bearer = headers.authorization?.replace(/^Bearer\s+/i, '')
      if (!bearer) return
      const claims = JSON.parse(Buffer.from(bearer.split('.')[1], 'base64url').toString('utf8'))
      const audience = Array.isArray(claims.aud) ? claims.aud : [claims.aud].filter(Boolean)
      if (claims.iss !== `${origin}/realms/streaming` || !audience.includes('streaming-api') || !Number.isInteger(claims.exp)) return
      const tokenPath = '/tmp/phase426b-playback-smoke-token.json'
      writeFileSync(tokenPath, JSON.stringify({ access_token: bearer, expires_at: claims.exp }) + '\n', { mode: 0o600 })
      chmodSync(tokenPath, 0o600)
      const resolve = resolveSmokeToken
      resolveSmokeToken = null
      resolve()
    }).catch(() => undefined)
  })
  page.on('response', response => {
    const url = new URL(response.url())
    const method = response.request().method()
    if (url.pathname.startsWith('/api/v1/')) apiResponses.push({ method, path: url.pathname, status: response.status() })
    if (url.pathname.startsWith('/broadcast-play/')) hlsResponses.push({ path: url.pathname, status: response.status() })
    if (/^\/api\/playback\/[^/]+\/session$/.test(url.pathname)) sessionResponses.push({ method, status: response.status() })
  })

  await page.goto(`${origin}/app`, { waitUntil: 'domcontentloaded' })
  await page.waitForFunction(() => document.querySelector('#username') || document.querySelector('#org-select'), undefined, { timeout: 15_000 })
  if (await page.locator('#username').count()) {
    await page.locator('#username').fill(owner.username)
    await page.locator('#password').fill(owner.password)
    await page.locator('#kc-login').click()
  }
  await page.locator('#org-select').waitFor({ state: 'visible', timeout: 60_000 })
  await page.waitForFunction(tenant => [...document.querySelectorAll('#org-select option')].some(option => option.value === tenant), tenantId, { timeout: 30_000 })
  await page.locator('#org-select').selectOption(tenantId)
  await page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/cameras' && response.request().method() === 'GET' && response.status() === 200, { timeout: 30_000 })
  await Promise.race([smokeTokenReady, page.waitForTimeout(5_000).then(() => { throw new Error('authenticated smoke token was not captured') })])
  assert.ok(apiResponses.some(item => item.path === '/api/v1/cameras' && item.status === 200))

  await page.getByRole('link', { name: /Broadcasts/ }).first().click()
  const card = page.locator('.broadcast-card').filter({ hasText: cameraName }).first()
  await card.waitFor({ state: 'visible', timeout: 30_000 })
  await card.getByText('LIVE', { exact: true }).waitFor({ state: 'visible' })
  const watchHref = await card.locator('a', { hasText: 'Open watch page' }).getAttribute('href')
  assert.ok(watchHref?.startsWith('/watch/'))
  await page.goto(new URL(watchHref, origin).toString(), { waitUntil: 'domcontentloaded' })
  const video = page.locator('video')
  await video.waitFor({ state: 'visible', timeout: 30_000 })
  await video.evaluate(element => { element.muted = true; void element.play() })
  await page.waitForFunction(() => {
    const element = document.querySelector('video')
    return element && element.readyState >= 2 && element.videoWidth > 0 && element.videoHeight > 0
      && element.getVideoPlaybackQuality().totalVideoFrames >= 10
  }, undefined, { timeout: 60_000 })
  const initial = await video.evaluate(element => ({ width: element.videoWidth, height: element.videoHeight, time: element.currentTime, frames: element.getVideoPlaybackQuality().totalVideoFrames }))
  writeFileSync('/tmp/phase426b-local-playback-active', `${Date.now()}\n`, { mode: 0o600 })
  await page.waitForTimeout(15_000)
  const final = await video.evaluate(element => ({ width: element.videoWidth, height: element.videoHeight, time: element.currentTime, frames: element.getVideoPlaybackQuality().totalVideoFrames }))
  assert.ok(final.width > 0 && final.height > 0)
  assert.ok(final.time - initial.time >= 12)
  assert.ok(final.frames > initial.frames + 20)
  assert.ok(hlsResponses.some(item => item.status === 200 && item.path.endsWith('.m3u8')))
  assert.ok(hlsResponses.some(item => item.status === 200 && /\.(ts|m4s)$/.test(item.path)))

  const release = page.waitForResponse(response => new URL(response.url()).pathname.endsWith('/session') && response.request().method() === 'DELETE', { timeout: 15_000 })
  await page.evaluate(() => { history.pushState({}, '', '/app'); window.dispatchEvent(new PopStateEvent('popstate', { state: history.state })) })
  await page.locator('#org-select').waitFor({ state: 'visible', timeout: 15_000 })
  assert.equal((await release).status(), 204)

  console.log(JSON.stringify({ result: 'PASS', entry: 'iMac loopback ingress through SSH forward; canonical TLS verified', login: 'fresh OIDC context', cameraCollection: 200, hlsPlaylist200: hlsResponses.filter(item => item.status === 200 && item.path.endsWith('.m3u8')).length, hlsSegments200: hlsResponses.filter(item => item.status === 200 && /\.(ts|m4s)$/.test(item.path)).length, decodedVideo: final, playbackSeconds: Math.round(final.time - initial.time), viewerSessionReleased: true }))
} catch (error) {
  const summary = { statuses: {}, playlists: 0, segments: 0 }
  for (const item of hlsResponses) {
    summary.statuses[item.status] = (summary.statuses[item.status] ?? 0) + 1
    if (item.status === 200 && item.path.endsWith('.m3u8')) summary.playlists++
    if (item.status === 200 && /\.(ts|m4s)$/.test(item.path)) summary.segments++
  }
  console.log(JSON.stringify({ result: 'FAILED', error: String(error).split('\n')[0], hls: summary, session: sessionResponses, api: apiResponses }))
  throw error
} finally {
  await browser.close()
}
