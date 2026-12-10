# OIDC origin and offline design

## Finding

Streaming production currently separates player, API and identity origins. `deploy/nginx/streaming-edge.conf.example` defines `watch.example.invalid`, `api.example.invalid`, and `id.example.invalid`. `docker-compose.streaming.production.yml` sets `KC_HOSTNAME` to `STREAMING_OIDC_BASE_URL`, strict hostname, `KC_PROXY_HEADERS=xforwarded`, and exact `KC_PROXY_TRUSTED_ADDRESSES`; player build receives `VITE_OIDC_ISSUER_URI`, client ID and redirect URI. Services receive `STREAMING_OIDC_ISSUER_URI`. Therefore issuer is already intended to be canonical and public in production, but the dev realm JSON has HTTP localhost redirects/origins and `sslRequired:none`; it is not a production realm. Production realm export contents must be checked per deployment.

The browser callback is the SPA route configured by `STREAMING_OIDC_REDIRECT_URI`; there is no server callback route in the inspected SPA architecture. Keycloak protocol endpoints are under `/realms/streaming/...`; public edge also permits `/resources/**`. A separate client does not repair issuer mismatch: `iss` in tokens and discovery issuer must exactly match the issuer configured by SPA and resource servers.

## Canonical issuer and local autonomy

Use one canonical HTTPS issuer, e.g. `https://id.installation.example/realms/streaming`, for local and remote browsers and all validating services. Resolve that same hostname to the local Keycloak/local ingress on the installation LAN and to the remote tunnel path from outside (split-horizon DNS). Keycloak must publish that canonical issuer and trusted proxy headers must only come from the local ingress's exact network identity. Local browser callback URI and Web Origin must include the local UI origin; public origins may be added exactly where required. Prefer local UI origin(s) and canonical identity hostname while avoiding broad wildcard origins.

Local DNS and local ingress TLS certificate must remain valid without Internet. Use a locally trusted CA or publicly issued certificate whose validity does not depend on online validation at request time; automate renewal while connected and alert well before expiry. Private CA trust must be provisioned to managed browsers/devices. Certificate expiry/replacement is an operational risk and requires documented offline renewal/recovery.

Keycloak, realm database, signing keys and local DNS remain on-site. Browser-to-Keycloak login/token refresh and local services' discovery/JWKS access resolve locally even when Internet, External Gateway, public DNS or remote tunnel is unavailable. Do not proxy local OIDC through External Gateway for local clients. Cache JWKS only according to existing service libraries; offline behavior after key rotation is bounded by cache and must be qualified. Refresh still depends on local Keycloak/session availability.

Remote users resolve canonical identity via public DNS and reach the same local Keycloak through the External Gateway installation tunnel. This means the external Gateway can observe OIDC credentials/tokens as a TLS endpoint if identity traffic is proxied there. Preferred deployment terminates public browser TLS at the External Gateway and carries HTTP through the tunnel; document this trust. A future end-to-end identity TLS design is separate work.

Required later changes (not made here): production realm exact redirect/Web Origin entries for local and remote UI origins; confirm `VITE_OIDC_REDIRECT_URI` and SPA fallback; stable public `KC_HOSTNAME`; proxy trust only for local ingress; split DNS; local certificate chain/trust and renewal; verify `APP_SECURITY_OIDC_ISSUER_URI`/JWKS discovery reachable locally with WAN disconnected; cookie Secure/SameSite and cross-origin CORS behavior for separate UI/API/identity hosts. Cross-origin access may require explicit credential-free bearer CORS policy; cookies are not presumed shared across hosts.

```mermaid
flowchart LR
 BrowserLocal -->|canonical id hostname via LAN DNS| LocalIngress
 BrowserRemote -->|canonical id hostname over HTTPS| ExternalGateway
 ExternalGateway -->|owned encrypted tunnel| Agent
 Agent --> LocalIngress
 LocalIngress --> Keycloak
 LocalIngress --> JavaGateway
 Services -->|issuer/JWKS canonical host via local DNS| Keycloak
```

Offline acceptance must physically disconnect WAN and External Gateway while proving local login, refresh, discovery/JWKS, local administration and live/archive playback. Runtime evidence is NOT RUN in 4.1B.
