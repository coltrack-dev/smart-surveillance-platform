package com.coltrack.kafka;

import java.util.Set;

/** Retry budgets for the tenant-aware Streaming lifecycle and status topics. */
public record StreamingKafkaRetryPolicy(long intervalMillis, long retries) {
    private static final StreamingKafkaRetryPolicy EXISTING_BOUNDED = new StreamingKafkaRetryPolicy(1_000, 3);
    private static final Set<String> STREAMING_TOPICS = Set.of(
            KafkaTopics.CAMERA_EVENTS,
            KafkaTopics.STREAM_EVENTS,
            "camera.websocket.events",
            "stream.websocket.events");

    public static StreamingKafkaRetryPolicy forTopic(String topic) {
        if (!STREAMING_TOPICS.contains(topic)) {
            throw new IllegalArgumentException("No Streaming retry policy for topic");
        }
        // Preserve C.4's measured 1s × 3 retry budget for every in-scope topic.
        return EXISTING_BOUNDED;
    }
}
