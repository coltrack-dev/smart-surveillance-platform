package com.coltrack.streamservice.media;

/** In-memory publisher/reader pair passed only to the private ingest and HLS clients. */
public record ScopedMediaCredentials(IssuedMediaCredential publish, IssuedMediaCredential read) {
    @Override
    public String toString() { return "ScopedMediaCredentials[publish=<redacted>, read=<redacted>]"; }
}
