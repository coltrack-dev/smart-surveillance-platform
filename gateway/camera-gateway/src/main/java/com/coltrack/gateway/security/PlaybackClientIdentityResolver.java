package com.coltrack.gateway.security;

import com.coltrack.identity.security.TenantWorkloadJwt;
import org.springframework.http.server.reactive.ServerHttpRequest;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.security.GeneralSecurityException;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import java.util.Optional;

/** Resolves a stable, non-reversible client key without trusting unverified proxy headers. */
public final class PlaybackClientIdentityResolver {
    public static final String CLIENT_KEY_ATTRIBUTE = PlaybackClientIdentityResolver.class.getName() + ".clientKey";
    private static final String IDENTITY_DOMAIN = "playback-rate-client-v1:";
    private final byte[] secret;
    private final List<Network> trustedProxies;

    public PlaybackClientIdentityResolver(StreamingEdgeProperties properties) {
        this.secret = TenantWorkloadJwt.decodeSecret(properties.getIdentitySecret());
        this.trustedProxies = parseTrustedProxies(properties.getTrustedProxyCidrs());
    }

    public Optional<String> resolve(ServerHttpRequest request) {
        InetSocketAddress remote = request.getRemoteAddress();
        if (remote == null || remote.getAddress() == null) return Optional.empty();
        String peer = remote.getAddress().getHostAddress();
        String client = isTrusted(peer)
                ? forwardedClient(request.getHeaders().getFirst("X-Forwarded-For"), peer)
                : peer;
        if (client == null) return Optional.empty();
        return Optional.of(hmac(IDENTITY_DOMAIN + client));
    }

    private String forwardedClient(String forwarded, String peer) {
        if (forwarded == null || forwarded.isBlank()) return null;
        String[] hops = forwarded.split(",", -1);
        if (hops.length > 10) return null;
        String candidate = peer;
        for (int index = hops.length - 1; index >= 0; index--) {
            String hop = numericAddress(hops[index].trim());
            if (hop == null) return null;
            if (!isTrusted(candidate)) return candidate;
            candidate = hop;
        }
        return candidate;
    }

    private boolean isTrusted(String address) {
        String numeric = numericAddress(address);
        if (numeric == null) return false;
        try {
            byte[] candidate = InetAddress.getByName(numeric).getAddress();
            return trustedProxies.stream().anyMatch(network -> network.matches(candidate));
        } catch (Exception malformed) {
            return false;
        }
    }

    private String hmac(String value) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret, "HmacSHA256"));
            return HexFormat.of().formatHex(mac.doFinal(value.getBytes(java.nio.charset.StandardCharsets.UTF_8)));
        } catch (GeneralSecurityException impossible) {
            throw new IllegalStateException("HMAC-SHA256 is unavailable", impossible);
        }
    }

    private static List<Network> parseTrustedProxies(String csv) {
        if (csv == null || csv.isBlank()) return List.of();
        List<Network> result = new ArrayList<>();
        for (String entry : csv.split(",")) {
            String cidr = entry.trim();
            if (cidr.isEmpty()) continue;
            String[] parts = cidr.split("/", -1);
            String normalized = numericAddress(parts[0]);
            if (normalized == null || parts.length > 2) throw new IllegalArgumentException("Invalid trusted proxy CIDR");
            try {
                byte[] address = InetAddress.getByName(normalized).getAddress();
                int bits = parts.length == 1 ? address.length * 8 : Integer.parseInt(parts[1]);
                if (bits < 0 || bits > address.length * 8) throw new IllegalArgumentException("Invalid trusted proxy CIDR");
                result.add(new Network(address, bits));
            } catch (Exception malformed) {
                throw new IllegalArgumentException("Invalid trusted proxy CIDR", malformed);
            }
        }
        return List.copyOf(result);
    }

    private record Network(byte[] address, int prefix) {
        boolean matches(byte[] candidate) {
            if (candidate.length != address.length) return false;
            int wholeBytes = prefix / 8;
            int remainingBits = prefix % 8;
            for (int i = 0; i < wholeBytes; i++) if (candidate[i] != address[i]) return false;
            if (remainingBits == 0) return true;
            int mask = 0xff << (8 - remainingBits);
            return (candidate[wholeBytes] & mask) == (address[wholeBytes] & mask);
        }
    }

    private static String numericAddress(String value) {
        if (value == null || value.isBlank() || value.contains("%") || value.startsWith("[") || value.endsWith("]")) return null;
        boolean ipv4 = value.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}");
        boolean ipv6 = value.indexOf(':') >= 0 && value.matches("[0-9A-Fa-f:.]+");
        if (!ipv4 && !ipv6) return null;
        try {
            return InetAddress.getByName(value).getHostAddress();
        } catch (Exception malformed) {
            return null;
        }
    }
}
