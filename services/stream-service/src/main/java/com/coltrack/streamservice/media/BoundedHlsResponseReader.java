package com.coltrack.streamservice.media;

import org.springframework.http.client.ClientHttpResponse;

import java.io.IOException;
import java.io.InputStream;
import java.util.Arrays;

/** Reads an upstream response without trusting Content-Length or buffering beyond the configured cap. */
public final class BoundedHlsResponseReader {
    private static final int READ_BUFFER_BYTES = 8192;

    private BoundedHlsResponseReader() {}

    public static byte[] read(ClientHttpResponse response, int maximumBytes) throws IOException {
        if (maximumBytes < 1) throw new IllegalArgumentException("maximumBytes must be positive");
        long declaredLength = response.getHeaders().getContentLength();
        if (declaredLength > maximumBytes) throw new ResponseTooLargeException();

        int initialCapacity = declaredLength >= 0
                ? Math.max(1, (int) declaredLength)
                : Math.min(maximumBytes, READ_BUFFER_BYTES);
        try (InputStream input = response.getBody()) {
            byte[] buffer = new byte[READ_BUFFER_BYTES];
            byte[] output = new byte[initialCapacity];
            int total = 0;
            int count;
            while ((count = input.read(buffer)) != -1) {
                if (count > maximumBytes - total) throw new ResponseTooLargeException();
                int required = total + count;
                if (required > output.length) {
                    int nextCapacity = Math.min(maximumBytes, Math.max(required,
                            Math.max(READ_BUFFER_BYTES, output.length * 2)));
                    output = Arrays.copyOf(output, nextCapacity);
                }
                System.arraycopy(buffer, 0, output, total, count);
                total += count;
            }
            return total == output.length ? output : Arrays.copyOf(output, total);
        }
    }

    public static final class ResponseTooLargeException extends IOException {
        public ResponseTooLargeException() { super("HLS upstream response exceeded its configured size limit"); }
    }
}
