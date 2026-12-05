# Web applications

This Vue 3 and TypeScript application contains the Surveillance interface, Streaming tenant/Broadcast administration, and the Broadcast player. The Streaming release builds the same frontend with OIDC settings; it does not introduce a second application. hls.js handles browser HLS playback, and STOMP is used for live status updates.

## Local development

Use Node.js/npm versions compatible with the checked-in Vite toolchain. From this directory:

```sh
npm ci
npm run dev
```

The local development server defaults to Vite's development port. Configure API, HLS, WebSocket and OIDC public origins in an untracked `.env.local` as required by the selected profile. Keep those origins aligned with Gateway CORS and the Keycloak client redirect URI. Never put client secrets or server credentials in browser environment variables.

For a production-style application bundle:

```sh
npm run build
```

`npm run build` runs Vue/TypeScript project checking and Vite bundling. Browser playback/OIDC acceptance is profile- and environment-specific; see the [Streaming dashboard](../docs/saas/SAAS_DASHBOARD.md), [MVP status](../docs/MVP_STATUS.md), and [test inventory](../docs/TEST_INVENTORY.md).

## Authentication and playback

Streaming mode uses OIDC Authorization Code with PKCE and a public browser client. Browser code must not contain a client secret. PRIVATE playback obtains a short-lived grant and renews it through the authorized API; playback URLs are not credentials to copy into logs or telemetry. Surveillance mode preserves its legacy route behavior.

For supported build variables, Compose profiles and release deployment, use the repository [README](../README.md) and [deployment modes](../docs/deployment-modes.md).
