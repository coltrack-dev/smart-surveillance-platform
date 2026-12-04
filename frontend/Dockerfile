# syntax=docker/dockerfile:1.7
FROM node:22-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN --mount=type=cache,id=streaming-npm-cache,target=/root/.npm,sharing=locked npm ci
COPY . .
ARG VITE_API_URL=http://localhost:8081/api
ARG VITE_AUTH_MODE=legacy
ARG VITE_OIDC_ISSUER_URI=
ARG VITE_OIDC_CLIENT_ID=
ARG VITE_OIDC_REALM=streaming
ARG VITE_OIDC_REDIRECT_URI=
ENV VITE_API_URL=${VITE_API_URL}
ENV VITE_AUTH_MODE=${VITE_AUTH_MODE}
ENV VITE_OIDC_ISSUER_URI=${VITE_OIDC_ISSUER_URI}
ENV VITE_OIDC_CLIENT_ID=${VITE_OIDC_CLIENT_ID}
ENV VITE_OIDC_REALM=${VITE_OIDC_REALM}
ENV VITE_OIDC_REDIRECT_URI=${VITE_OIDC_REDIRECT_URI}
RUN npm run build

FROM nginx:1.27-alpine
ARG SOURCE_REVISION=unknown
ARG RELEASE_VERSION=unknown
LABEL org.opencontainers.image.revision=$SOURCE_REVISION \
      org.opencontainers.image.version=$RELEASE_VERSION \
      org.opencontainers.image.title="Streaming Broadcast player"
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
