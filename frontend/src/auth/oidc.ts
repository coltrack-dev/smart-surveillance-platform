import Keycloak from 'keycloak-js'
import { authMode, oidcClientId, oidcIssuer, oidcRealm, oidcRedirectUri } from '@/runtimeConfig'

const oidcEnabled = authMode === 'oidc'

const keycloak = oidcEnabled
  ? new Keycloak({
      url: oidcIssuer!.replace(/\/realms\/[^/]+\/?$/, ''),
      realm: oidcRealm!,
      clientId: oidcClientId!
    })
  : null

let initialization: Promise<boolean> | null = null

function authenticationRedirectUri(): string {
  // A private watch page can trigger check-sso before the Keycloak adapter has
  // an access token in this tab. Keep the requested page across the canonical
  // root callback because Keycloak clients use exact redirect URIs.
  if (window.location.pathname.startsWith('/watch/')) {
    const postLoginPath = `${window.location.pathname}${window.location.search}`
    if (postLoginPath !== '/') sessionStorage.setItem('streaming.postLoginPath', postLoginPath)
  }
  return oidcRedirectUri || `${window.location.origin}/`
}

export function isOidcEnabled(): boolean {
  return oidcEnabled
}

export function getCurrentIdentity() {
  if (!keycloak || !keycloak.authenticated) return null
  return {
    username: keycloak.tokenParsed?.preferred_username ?? keycloak.tokenParsed?.name ?? 'Account',
    email: keycloak.tokenParsed?.email ?? '',
    emailVerified: keycloak.tokenParsed?.email_verified === true
  }
}

export function initializeAuthentication(): Promise<boolean> {
  if (!keycloak) return Promise.resolve(false)
  if (!initialization) {
    initialization = keycloak.init({
      onLoad: 'check-sso',
      pkceMethod: 'S256',
      checkLoginIframe: false,
      redirectUri: authenticationRedirectUri()
    })
  }
  return initialization
}

async function beginLogin(): Promise<void> {
  if (!keycloak) return
  const postLoginPath = `${window.location.pathname}${window.location.search}`
  if (window.location.pathname !== '/') sessionStorage.setItem('streaming.postLoginPath', postLoginPath)
  const callbackUri = oidcRedirectUri || `${window.location.origin}/`
  await keycloak.login({ redirectUri: callbackUri })
}

export async function requireLogin(): Promise<boolean> {
  if (!keycloak) return true
  const authenticated = await initializeAuthentication()
  if (authenticated) return true
  await beginLogin()
  return false
}

export async function getAccessToken(): Promise<string | null> {
  if (!keycloak || !(await initializeAuthentication()) || !keycloak.token) return null
  try {
    await keycloak.updateToken(30)
    return keycloak.token ?? null
  } catch {
    await beginLogin()
    return null
  }
}

export async function logout(): Promise<void> {
  if (!keycloak) return
  await keycloak.logout({ redirectUri: window.location.origin })
}
