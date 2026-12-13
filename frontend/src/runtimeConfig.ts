type RuntimeConfig = {
  apiBaseUrl?: string
  keycloakUrl?: string
  keycloakRealm?: string
  keycloakClientId?: string
  keycloakRedirectUri?: string
  authMode?: string
}

const runtime = (window as Window & { __SURVEILLANCE_CONFIG__?: RuntimeConfig }).__SURVEILLANCE_CONFIG__ ?? {}

function configured(value: string | undefined, fallback: string | undefined, name: string): string | undefined {
  const selected = value ?? fallback
  if (selected === undefined || selected === '') return undefined
  if (selected.includes('://') && !/^https?:\/\//.test(selected)) throw new Error(`Invalid ${name}`)
  return selected
}

export const authMode = configured(runtime.authMode, import.meta.env.VITE_AUTH_MODE, 'auth mode') ?? 'legacy'
export const apiBaseUrl = configured(runtime.apiBaseUrl, import.meta.env.VITE_API_URL, 'API URL') ?? '/api'
export const oidcRealm = configured(runtime.keycloakRealm, import.meta.env.VITE_OIDC_REALM, 'OIDC realm')
export const oidcClientId = configured(runtime.keycloakClientId, import.meta.env.VITE_OIDC_CLIENT_ID, 'OIDC client')
export const oidcIssuer = runtime.keycloakUrl
  ? `${configured(runtime.keycloakUrl, undefined, 'Keycloak URL')!.replace(/\/$/, '')}/realms/${oidcRealm ?? ''}`
  : configured(import.meta.env.VITE_OIDC_ISSUER_URI, undefined, 'OIDC issuer')
export const oidcRedirectUri = configured(
  runtime.keycloakRedirectUri,
  runtime.authMode === 'oidc' ? `${window.location.origin}/` : import.meta.env.VITE_OIDC_REDIRECT_URI,
  'OIDC redirect URI'
)

if (authMode === 'oidc' && (!oidcRealm || !oidcClientId || !oidcIssuer)) {
  throw new Error('OIDC runtime configuration requires Keycloak URL, realm and client ID')
}
if (!apiBaseUrl.startsWith('/') && new URL(apiBaseUrl, window.location.origin).origin !== window.location.origin) {
  if (runtime.apiBaseUrl !== undefined) throw new Error('Runtime API URL must be same-origin')
}
if (runtime.keycloakRedirectUri !== undefined && new URL(oidcRedirectUri!, window.location.origin).origin !== window.location.origin) {
  throw new Error('Runtime OIDC redirect URI must be same-origin')
}
