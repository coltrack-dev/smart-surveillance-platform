package com.coltrack.kafka;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

class StreamingKafkaRetryPolicyTest {
    @Test
    void allStreamingLifecycleAndSnapshotTopicsRetainTheBoundedRetryBudget() {
        for (String topic : new String[]{KafkaTopics.CAMERA_EVENTS, KafkaTopics.STREAM_EVENTS,
                "camera.websocket.events", "stream.websocket.events"}) {
            assertEquals(new StreamingKafkaRetryPolicy(1_000, 3), StreamingKafkaRetryPolicy.forTopic(topic));
        }
    }

    @Test
    void unrelatedTopicsDoNotReceiveTheStreamingPolicy() {
        assertThrows(IllegalArgumentException.class, () -> StreamingKafkaRetryPolicy.forTopic("recording.events"));
    }
}
