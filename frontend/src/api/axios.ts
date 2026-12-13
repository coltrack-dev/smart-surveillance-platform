import axios from "axios";
import { getAccessToken } from "@/auth/oidc";
import { apiBaseUrl } from "@/runtimeConfig";

const apiUrl = apiBaseUrl;

const api = axios.create({

    baseURL: apiUrl,

    timeout: 5000

});

api.interceptors.request.use(async (config) => {
    const token = await getAccessToken();
    if (token) config.headers.set("Authorization", "Bearer " + token);
    return config;
});

export default api;
