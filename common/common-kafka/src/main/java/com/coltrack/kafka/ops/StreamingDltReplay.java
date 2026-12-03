package com.coltrack.kafka.ops;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermission;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.TopicPartition;
import org.apache.kafka.common.header.Header;
import org.apache.kafka.common.header.Headers;
import org.apache.kafka.common.header.internals.RecordHeaders;
import org.apache.kafka.common.serialization.ByteArrayDeserializer;
import org.apache.kafka.common.serialization.ByteArraySerializer;
import org.springframework.kafka.support.KafkaHeaders;

/** Local operator command; deliberately not exposed as an application endpoint. */
public final class StreamingDltReplay {
    private static final int MAX_REPLAY_ATTEMPTS = 3;
    private static final Duration POLL = Duration.ofMillis(500);
    private static final ObjectMapper JSON = new ObjectMapper();

    private StreamingDltReplay() {}

    public static void main(String[] args) {
        try {
            Map<String, String> options = parse(args);
            Result result = replay(options);
            System.out.println(JSON.writeValueAsString(Map.of(
                    "status", "PUBLISHED",
                    "eventId", result.eventId(),
                    "tenantId", result.tenantId(),
                    "sourceTopic", result.sourceTopic(),
                    "sourcePartition", result.sourcePartition(),
                    "dltOffset", result.dltOffset(),
                    "replayAttempt", result.attempt())));
        } catch (Exception failure) {
            // Kafka errors and record payloads can contain sensitive values; emit only the type.
            System.err.println("DLT replay rejected or failed: " + failureCode(failure));
            System.exit(2);
        }
    }

    private static String failureCode(Exception failure) {
        String message = failure.getMessage();
        if ("DLT origin metadata does not match the selected topic partition".equals(message)) return "DLT_ORIGIN_MISMATCH";
        if ("Missing or repeated DLT origin header".equals(message)) return "DLT_ORIGIN_HEADER_INVALID";
        if ("Missing or repeated Kafka metadata header".equals(message)) return "EVENT_METADATA_INVALID";
        if ("Event identity confirmation mismatch".equals(message)) return "EVENT_ID_MISMATCH";
        if ("Kafka key and resource metadata do not match".equals(message)) return "RESOURCE_KEY_MISMATCH";
        if ("Replay requires complete versioned lifecycle metadata".equals(message)) return "EVENT_METADATA_INCOMPLETE";
        if ("Selected DLT offset is unavailable".equals(message)) return "DLT_OFFSET_UNAVAILABLE";
        if ("Operator is not authorized for DLT replay".equals(message)) return "OPERATOR_UNAUTHORIZED";
        if ("Audit journal must be accessible only to its owner".equals(message)
                || "Audit directory must not be writable by group or other users".equals(message)) return "AUDIT_PATH_UNSAFE";
        if ("DLT record was already replayed or requires manual audit review".equals(message)) return "DLT_REPLAY_ALREADY_ATTEMPTED";
        if ("Replay attempt limit exceeded".equals(message)) return "REPLAY_ATTEMPT_LIMIT";
        if ("Topic is outside Streaming replay scope".equals(message)) return "TOPIC_OUT_OF_SCOPE";
        if (failure instanceof NumberFormatException || failure instanceof IllegalArgumentException) return "VALIDATION_REJECTED";
        return failure.getClass().getSimpleName();
    }

    static Result replay(Map<String, String> options) throws Exception {
        String dltTopic = required(options, "dlt-topic");
        String sourceTopic = sourceTopic(dltTopic);
        int partition = Integer.parseInt(required(options, "partition"));
        long offset = Long.parseLong(required(options, "offset"));
        if (partition < 0 || offset < 0) throw new IllegalArgumentException("Invalid DLT coordinate");
        UUID expectedEventId = UUID.fromString(required(options, "event-id"));
        String operator = required(options, "operator");
        String ticket = required(options, "ticket");
        if (!ticket.matches("[A-Z0-9][A-Z0-9-]{2,63}")) throw new IllegalArgumentException("Invalid change ticket");
        authorize(operator, Path.of(required(options, "operators-file")));
        Path auditPath = Path.of(required(options, "audit-file"));
        String bootstrap = required(options, "bootstrap-servers");

        Properties consumerProperties = new Properties();
        consumerProperties.put(ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, bootstrap);
        consumerProperties.put(ConsumerConfig.GROUP_ID_CONFIG, "streaming-dlt-replay-" + UUID.randomUUID());
        consumerProperties.put(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, "false");
        consumerProperties.put(ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "none");
        consumerProperties.put(ConsumerConfig.ISOLATION_LEVEL_CONFIG, "read_committed");
        consumerProperties.put(ConsumerConfig.KEY_DESERIALIZER_CLASS_CONFIG, ByteArrayDeserializer.class.getName());
        consumerProperties.put(ConsumerConfig.VALUE_DESERIALIZER_CLASS_CONFIG, ByteArrayDeserializer.class.getName());
        configureSasl(consumerProperties, System.getenv("STREAMING_KAFKA_DLT_OPERATOR_PASSWORD"));

        try (ReplayAuditJournal audit = new ReplayAuditJournal(auditPath);
             KafkaConsumer<byte[], byte[]> consumer = new KafkaConsumer<>(consumerProperties)) {
            String coordinate = dltTopic + ":" + partition + ":" + offset;
            if (audit.hasCoordinate(coordinate)) throw new IllegalStateException("DLT record was already replayed or requires manual audit review");
            TopicPartition dltPartition = new TopicPartition(dltTopic, partition);
            consumer.assign(List.of(dltPartition));
            consumer.seek(dltPartition, offset);
            ConsumerRecord<byte[], byte[]> record = exactRecord(consumer, dltTopic, partition, offset);
            ReplayRecord validated = validate(record, sourceTopic, partition, expectedEventId);
            if (validated.attempt() > MAX_REPLAY_ATTEMPTS) throw new IllegalStateException("Replay attempt limit exceeded");
            audit.append("STARTED", coordinate, sourceTopic, validated.sourcePartition(),
                    validated.sourceOffset(), validated.eventId().toString(), validated.tenantId().toString(),
                    operator, ticket, validated.attempt());
            try (KafkaProducer<byte[], byte[]> producer = new KafkaProducer<>(producerProperties(bootstrap))) {
                RecordHeaders replayHeaders = replayHeaders(record.headers(), coordinate, validated.attempt());
                ProducerRecord<byte[], byte[]> replay = new ProducerRecord<>(sourceTopic,
                        validated.sourcePartition(), record.key(), record.value(), replayHeaders);
                producer.send(replay).get(Duration.ofSeconds(15).toMillis(), java.util.concurrent.TimeUnit.MILLISECONDS);
                audit.append("PUBLISHED", coordinate, sourceTopic, validated.sourcePartition(),
                        validated.sourceOffset(), validated.eventId().toString(), validated.tenantId().toString(),
                        operator, ticket, validated.attempt());
            } catch (Exception sendFailure) {
                audit.append("FAILED_REQUIRES_REVIEW", coordinate, sourceTopic, validated.sourcePartition(),
                        validated.sourceOffset(), validated.eventId().toString(), validated.tenantId().toString(),
                        operator, ticket, validated.attempt());
                throw sendFailure;
            }
            return new Result(sourceTopic, validated.sourcePartition(), offset,
                    validated.eventId().toString(), validated.tenantId().toString(), validated.attempt());
        }
    }

    static ReplayRecord validate(ConsumerRecord<byte[], byte[]> record, String sourceTopic,
            int selectedDltPartition, UUID expectedEventId) {
        if (!SetTopics.ALLOWED.contains(sourceTopic)) throw new IllegalArgumentException("Topic is outside Streaming replay scope");
        if (record.key() == null || record.value() == null) throw new IllegalArgumentException("Empty DLT record");
        String originalTopic = headerText(record.headers(), KafkaHeaders.DLT_ORIGINAL_TOPIC);
        int originalPartition = headerInt(record.headers(), KafkaHeaders.DLT_ORIGINAL_PARTITION);
        long originalOffset = headerLong(record.headers(), KafkaHeaders.DLT_ORIGINAL_OFFSET);
        if (!sourceTopic.equals(originalTopic) || originalPartition != selectedDltPartition || originalOffset < 0) {
            throw new IllegalArgumentException("DLT origin metadata does not match the selected topic partition");
        }
        UUID eventId = UUID.fromString(headerText(record.headers(), "eventId"));
        UUID resourceId = UUID.fromString(headerText(record.headers(), "resourceId"));
        UUID tenantId = UUID.fromString(headerText(record.headers(), "tenantId"));
        if (!eventId.equals(expectedEventId)) throw new IllegalArgumentException("Event identity confirmation mismatch");
        if (headerText(record.headers(), "schemaVersion").equals("1") == false
                || headerText(record.headers(), "eventType").isBlank()
                || headerText(record.headers(), "eventCreatedAt").isBlank()
                || headerText(record.headers(), "correlationId").isBlank()) {
            throw new IllegalArgumentException("Replay requires complete versioned lifecycle metadata");
        }
        if (!new String(record.key(), StandardCharsets.UTF_8).equals(resourceId.toString())) {
            throw new IllegalArgumentException("Kafka key and resource metadata do not match");
        }
        int previousAttempts = optionalHeaderInt(record.headers(), "f2-replay-count", 0);
        return new ReplayRecord(eventId, tenantId, originalPartition, originalOffset, previousAttempts + 1);
    }

    private static ConsumerRecord<byte[], byte[]> exactRecord(KafkaConsumer<byte[], byte[]> consumer,
            String topic, int partition, long offset) {
        long deadline = System.nanoTime() + Duration.ofSeconds(10).toNanos();
        TopicPartition tp = new TopicPartition(topic, partition);
        while (System.nanoTime() < deadline) {
            for (ConsumerRecord<byte[], byte[]> record : consumer.poll(POLL)) {
                if (record.offset() == offset) return record;
                if (record.offset() > offset) throw new IllegalArgumentException("Selected DLT offset is unavailable");
            }
        }
        throw new IllegalArgumentException("Selected DLT offset is unavailable");
    }

    private static Properties producerProperties(String bootstrap) {
        Properties properties = new Properties();
        properties.put(ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, bootstrap);
        properties.put(ProducerConfig.KEY_SERIALIZER_CLASS_CONFIG, ByteArraySerializer.class.getName());
        properties.put(ProducerConfig.VALUE_SERIALIZER_CLASS_CONFIG, ByteArraySerializer.class.getName());
        properties.put(ProducerConfig.ACKS_CONFIG, "all");
        properties.put(ProducerConfig.ENABLE_IDEMPOTENCE_CONFIG, "true");
        configureSasl(properties, System.getenv("STREAMING_KAFKA_DLT_OPERATOR_PASSWORD"));
        return properties;
    }

    static void configureSasl(Properties properties, String password) {
        if (password == null || password.isBlank()) return;
        if (!password.matches("[A-Za-z0-9_-]{32,128}")) {
            throw new IllegalArgumentException("Invalid DLT operator broker credential configuration");
        }
        properties.put("security.protocol", "SASL_PLAINTEXT");
        properties.put("sasl.mechanism", "PLAIN");
        properties.put("sasl.jaas.config",
                "org.apache.kafka.common.security.plain.PlainLoginModule required username=\"dlt_operator\" password=\""
                        + password + "\";");
    }

    private static RecordHeaders replayHeaders(Headers source, String coordinate, int attempt) {
        RecordHeaders headers = new RecordHeaders();
        for (Header header : source) {
            String name = header.key();
            if (name.startsWith("kafka_dlt-") || name.startsWith("f2-replay-")) continue;
            headers.add(name, header.value().clone());
        }
        headers.add("f2-replay-count", Integer.toString(attempt).getBytes(StandardCharsets.UTF_8));
        headers.add("f2-replay-source", coordinate.getBytes(StandardCharsets.UTF_8));
        return headers;
    }

    private static String sourceTopic(String dltTopic) {
        if (!dltTopic.endsWith(".DLT")) throw new IllegalArgumentException("Not a DLT topic");
        String source = dltTopic.substring(0, dltTopic.length() - 4);
        if (!SetTopics.ALLOWED.contains(source)) throw new IllegalArgumentException("Topic is outside Streaming replay scope");
        return source;
    }

    static void authorize(String requestedOperator, Path allowlist) throws Exception {
        if (Files.isSymbolicLink(allowlist) || !Files.isRegularFile(allowlist, LinkOption.NOFOLLOW_LINKS)) {
            throw new SecurityException("Operator allowlist is unavailable");
        }
        try {
            Set<PosixFilePermission> permissions = Files.getPosixFilePermissions(allowlist);
            if (permissions.contains(PosixFilePermission.GROUP_WRITE)
                    || permissions.contains(PosixFilePermission.OTHERS_WRITE)) {
                throw new SecurityException("Operator allowlist permissions are unsafe");
            }
        } catch (UnsupportedOperationException ignored) {
            // The runtime deployment must provide an OS-protected allowlist on non-POSIX hosts.
        }
        String processUser = ProcessHandle.current().info().user()
                .orElseThrow(() -> new SecurityException("OS process identity is unavailable"));
        if (!processUser.equals(requestedOperator)
                || Files.readAllLines(allowlist, StandardCharsets.UTF_8).stream()
                .map(String::trim).filter(line -> !line.isEmpty() && !line.startsWith("#"))
                .noneMatch(requestedOperator::equals)) {
            throw new SecurityException("Operator is not authorized for DLT replay");
        }
    }

    private static String headerText(Headers headers, String name) {
        List<Header> values = new ArrayList<>();
        headers.headers(name).forEach(values::add);
        if (values.size() != 1 || values.getFirst().value() == null) {
            throw new IllegalArgumentException("Missing or repeated Kafka metadata header");
        }
        return new String(values.getFirst().value(), StandardCharsets.UTF_8);
    }

    private static int headerInt(Headers headers, String name) {
        byte[] bytes = headerBytes(headers, name);
        if (bytes.length == Integer.BYTES) return java.nio.ByteBuffer.wrap(bytes).getInt();
        return Integer.parseInt(new String(bytes, StandardCharsets.UTF_8));
    }

    private static long headerLong(Headers headers, String name) {
        byte[] bytes = headerBytes(headers, name);
        if (bytes.length == Long.BYTES) return java.nio.ByteBuffer.wrap(bytes).getLong();
        return Long.parseLong(new String(bytes, StandardCharsets.UTF_8));
    }

    private static int optionalHeaderInt(Headers headers, String name, int fallback) {
        List<Header> values = new ArrayList<>();
        headers.headers(name).forEach(values::add);
        if (values.isEmpty()) return fallback;
        if (values.size() != 1) throw new IllegalArgumentException("Repeated replay-control header");
        int count = Integer.parseInt(new String(values.getFirst().value(), StandardCharsets.UTF_8));
        if (count < 0 || count >= MAX_REPLAY_ATTEMPTS) throw new IllegalArgumentException("Replay attempt limit exceeded");
        return count;
    }

    private static byte[] headerBytes(Headers headers, String name) {
        List<Header> values = new ArrayList<>();
        headers.headers(name).forEach(values::add);
        if (values.size() != 1 || values.getFirst().value() == null) {
            throw new IllegalArgumentException("Missing or repeated DLT origin header");
        }
        return values.getFirst().value();
    }

    private static Map<String, String> parse(String[] args) {
        Map<String, String> result = new HashMap<>();
        for (int i = 0; i < args.length; i++) {
            if (!args[i].startsWith("--") || i + 1 == args.length || args[i + 1].startsWith("--")) {
                throw new IllegalArgumentException("Invalid command arguments");
            }
            if (result.put(args[i].substring(2), args[++i]) != null) {
                throw new IllegalArgumentException("Duplicate command argument");
            }
        }
        if (!result.keySet().equals(SetTopics.REQUIRED_OPTIONS)) throw new IllegalArgumentException("Invalid command arguments");
        return result;
    }

    private static String required(Map<String, String> options, String name) {
        String value = options.get(name);
        if (value == null || value.isBlank()) throw new IllegalArgumentException("Missing command argument");
        return value;
    }

    record ReplayRecord(UUID eventId, UUID tenantId, int sourcePartition, long sourceOffset, int attempt) {}
    record Result(String sourceTopic, int sourcePartition, long dltOffset, String eventId, String tenantId, int attempt) {}

    private static final class SetTopics {
        static final java.util.Set<String> ALLOWED = java.util.Set.of(
                "camera.events", "stream.events", "camera.websocket.events", "stream.websocket.events");
        static final java.util.Set<String> REQUIRED_OPTIONS = java.util.Set.of("bootstrap-servers", "dlt-topic",
                "partition", "offset", "event-id", "operator", "ticket", "operators-file", "audit-file");
    }
}
