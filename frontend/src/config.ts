import { apiBaseUrl } from "@/runtimeConfig";

export const API_URL = apiBaseUrl;

export const HLS_URL =
    import.meta.env.VITE_HLS_URL ??
    window.location.origin;

export const WS_URL =
    import.meta.env.VITE_WS_URL ??
    `${window.location.protocol === "https:" ? "wss" : "ws"}://${window.location.hostname}:8080/ws`;
