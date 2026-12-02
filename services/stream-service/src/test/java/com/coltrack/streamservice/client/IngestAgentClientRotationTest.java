package com.coltrack.streamservice.client;

import com.coltrack.streamservice.client.dto.agent.AgentOutput;
import com.coltrack.streamservice.client.dto.agent.AgentStartPipelineRequest;
import com.coltrack.streamservice.config.IngestAgentProperties;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestClient;

import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.method;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withStatus;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;
import static org.springframework.http.HttpStatus.ACCEPTED;
import static org.springframework.http.HttpStatus.CONFLICT;

class IngestAgentClientRotationTest {
    private static final UUID CAMERA = UUID.fromString("7039d810-4154-4b6f-ae3c-85fb22452987");
    private static final UUID OLD_COMMAND = UUID.fromString("ff0ea499-9c96-4eaf-99af-709ca2a3fa9d");
    private static final UUID NEW_COMMAND = UUID.fromString("b20e0d6f-9dd1-4dcc-954d-1a05a17d792c");

    @Test
    void replacesOnlyTheCameraPipelineWhenScopedGenerationChanged() {
        RestClient.Builder builder = RestClient.builder().baseUrl("http://agent.test");
        MockRestServiceServer server = MockRestServiceServer.bindTo(builder).build();
        IngestAgentClient client = new IngestAgentClient(builder, properties());
        server.expect(requestTo("http://agent.test/v1/pipelines"))
                .andExpect(method(HttpMethod.POST)).andRespond(withStatus(CONFLICT));
        server.expect(requestTo("http://agent.test/v1/pipelines/" + CAMERA))
                .andExpect(method(HttpMethod.GET)).andRespond(withSuccess(status(OLD_COMMAND), MediaType.APPLICATION_JSON));
        server.expect(requestTo("http://agent.test/v1/pipelines/" + CAMERA))
                .andExpect(method(HttpMethod.DELETE)).andRespond(withSuccess(status(OLD_COMMAND), MediaType.APPLICATION_JSON));
        server.expect(requestTo("http://agent.test/v1/pipelines"))
                .andExpect(method(HttpMethod.POST)).andRespond(withStatus(ACCEPTED)
                        .contentType(MediaType.APPLICATION_JSON).body(status(NEW_COMMAND)));

        assertEquals(NEW_COMMAND, client.start(request(NEW_COMMAND)).commandId());
        server.verify();
    }

    @Test
    void reusesExistingPipelineWhenScopedGenerationMatches() {
        RestClient.Builder builder = RestClient.builder().baseUrl("http://agent.test");
        MockRestServiceServer server = MockRestServiceServer.bindTo(builder).build();
        IngestAgentClient client = new IngestAgentClient(builder, properties());
        server.expect(requestTo("http://agent.test/v1/pipelines"))
                .andExpect(method(HttpMethod.POST)).andRespond(withStatus(CONFLICT));
        server.expect(requestTo("http://agent.test/v1/pipelines/" + CAMERA))
                .andExpect(method(HttpMethod.GET)).andRespond(withSuccess(status(NEW_COMMAND), MediaType.APPLICATION_JSON));

        assertEquals(NEW_COMMAND, client.start(request(NEW_COMMAND)).commandId());
        server.verify();
    }

    private static AgentStartPipelineRequest request(UUID commandId) {
        return new AgentStartPipelineRequest(commandId, CAMERA, "rtsp://source.test/live", "TCP", "COPY",
                AgentOutput.rtsp("rtsp://credential@mediamtx.test/canonical-path"),
                "rtsp://read@mediamtx.test/canonical-path", true, true);
    }

    private static String status(UUID commandId) {
        return """
                {"agentId":"test-agent","commandId":"%s","cameraId":"%s","state":"RUNNING",
                 "pid":123,"restartCount":0,"outputUrl":"rtsp://***@mediamtx.test/path",
                 "lastError":null,"updatedAtEpochMs":1}
                """.formatted(commandId, CAMERA);
    }

    private static IngestAgentProperties properties() {
        IngestAgentProperties properties = new IngestAgentProperties();
        properties.setBaseUrl("http://agent.test");
        properties.setToken("synthetic-agent-token");
        return properties;
    }
}
