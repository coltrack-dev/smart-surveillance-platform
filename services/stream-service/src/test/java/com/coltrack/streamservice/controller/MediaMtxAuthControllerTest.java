package com.coltrack.streamservice.controller;

import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialProperties;
import com.coltrack.streamservice.client.AgentManagerMediaAuthorizationClient;
import com.coltrack.streamservice.service.MediaCredentialService;
import org.springframework.mock.web.MockHttpServletRequest;
import org.junit.jupiter.api.Test;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class MediaMtxAuthControllerTest {
    private final MediaCredentialService credentials = mock(MediaCredentialService.class);
    private final MediaCredentialProperties properties = properties();
    private final MediaMtxAuthController controller = new MediaMtxAuthController(credentials, properties);

    @Test
    void acceptsOnlyAuthorizedRtspPublishAndHlsOrRtspReadRequests() {
        var publish = request("publish", "rtsp", "tenant/camera");
        var read = request("read", "hls", "tenant/camera");
        when(credentials.authorize("credential-id", "secret-value", MediaCredentialAction.PUBLISH, "tenant/camera"))
                .thenReturn(true);
        when(credentials.authorize("credential-id", "secret-value", MediaCredentialAction.READ, "tenant/camera"))
                .thenReturn(true);

        assertEquals(204, controller.authorize(publish, requestFrom("172.30.250.2")).getStatusCode().value());
        assertEquals(204, controller.authorize(read, requestFrom("172.30.250.2")).getStatusCode().value());
        verify(credentials).authorize("credential-id", "secret-value", MediaCredentialAction.PUBLISH, "tenant/camera");
        verify(credentials).authorize("credential-id", "secret-value", MediaCredentialAction.READ, "tenant/camera");
    }

    @Test
    void rejectsUnsupportedActionsProtocolsAndDependencyFailuresWithoutEchoingCredentials() {
        var unsupported = request("api", "rtsp", "tenant/camera");
        var wrongProtocol = request("publish", "hls", "tenant/camera");
        var dependencyFailure = request("read", "hls", "tenant/camera");
        when(credentials.authorize("credential-id", "secret-value", MediaCredentialAction.READ, "tenant/camera"))
                .thenThrow(new IllegalStateException("secret-value"));

        assertEquals(401, controller.authorize(unsupported, requestFrom("172.30.250.2")).getStatusCode().value());
        assertEquals(401, controller.authorize(wrongProtocol, requestFrom("172.30.250.2")).getStatusCode().value());
        var response = controller.authorize(dependencyFailure, requestFrom("172.30.250.2"));
        assertEquals(401, response.getStatusCode().value());
        assertFalse(dependencyFailure.toString().contains("secret-value"));
        verify(credentials).authorize("credential-id", "secret-value", MediaCredentialAction.READ, "tenant/camera");
        verifyNoMoreInteractions(credentials);
    }

    @Test
    void rejectsUnexpectedCallerAndBlankPeerConfigurationBeforeCredentialLookup() {
        var body = request("read", "hls", "tenant/camera");
        assertEquals(403, controller.authorize(body, requestFrom("172.30.0.15")).getStatusCode().value());
        properties.setCallbackPeerAddress("");
        assertEquals(403, controller.authorize(body, requestFrom("172.30.250.2")).getStatusCode().value());
        verifyNoInteractions(credentials);
    }

    @Test
    void edgePublishCallbackRequiresCurrentManagerAssignmentAndPersistsExactConnectionReference() {
        UUID tenant = UUID.randomUUID(), agent = UUID.randomUUID(), camera = UUID.randomUUID(), credential = UUID.randomUUID();
        UUID connection = UUID.randomUUID();
        var binding = new MediaCredentialService.AgentCredentialBinding(tenant, agent, camera, credential,
                4L, 8L, 2, tenant + "/" + camera, com.coltrack.streamservice.media.MediaCredentialState.ACTIVE,
                java.time.Instant.now().plusSeconds(90), null);
        AgentManagerMediaAuthorizationClient manager = mock(AgentManagerMediaAuthorizationClient.class);
        MediaMtxAuthController secured = new MediaMtxAuthController(credentials, properties, manager);
        when(credentials.authorize(credential.toString(), "secret-value", MediaCredentialAction.PUBLISH, tenant + "/" + camera)).thenReturn(true);
        when(credentials.agentBinding(credential)).thenReturn(java.util.Optional.of(binding));

        when(manager.isCurrentAssignment(tenant, agent, camera, 8, 4)).thenReturn(false);
        assertEquals(401, secured.authorize(new MediaMtxAuthController.AuthRequest(credential.toString(), "secret-value", null,
                "127.0.0.1", "publish", tenant + "/" + camera, "rtsp", connection.toString(), null, null),
                requestFrom("172.30.250.2")).getStatusCode().value());
        verify(credentials, never()).recordAuthorizedAgentConnection(any(), any());

        when(manager.isCurrentAssignment(tenant, agent, camera, 8, 4)).thenReturn(true);
        when(credentials.recordAuthorizedAgentConnection(credential, connection)).thenReturn(true);
        assertEquals(204, secured.authorize(new MediaMtxAuthController.AuthRequest(credential.toString(), "secret-value", null,
                "127.0.0.1", "publish", tenant + "/" + camera, "rtsp", connection.toString(), null, null),
                requestFrom("172.30.250.2")).getStatusCode().value());
        verify(credentials).recordAuthorizedAgentConnection(credential, connection);
    }

    private static MediaMtxAuthController.AuthRequest request(String action, String protocol, String path) {
        return new MediaMtxAuthController.AuthRequest("credential-id", "secret-value", null,
                "127.0.0.1", action, path, protocol, "connection-id", null, "mediamtx");
    }

    private static MediaCredentialProperties properties() {
        MediaCredentialProperties result = new MediaCredentialProperties();
        result.setCallbackPeerAddress("172.30.250.2");
        return result;
    }

    private static MockHttpServletRequest requestFrom(String address) {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.setRemoteAddr(address);
        return request;
    }
}
