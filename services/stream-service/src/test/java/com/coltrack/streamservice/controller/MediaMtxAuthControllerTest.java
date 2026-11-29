package com.coltrack.streamservice.controller;

import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.service.MediaCredentialService;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class MediaMtxAuthControllerTest {
    private final MediaCredentialService credentials = mock(MediaCredentialService.class);
    private final MediaMtxAuthController controller = new MediaMtxAuthController(credentials);

    @Test
    void acceptsOnlyAuthorizedRtspPublishAndHlsOrRtspReadRequests() {
        var publish = request("publish", "rtsp", "tenant/camera");
        var read = request("read", "hls", "tenant/camera");
        when(credentials.authorize("credential-id", "secret-value", MediaCredentialAction.PUBLISH, "tenant/camera"))
                .thenReturn(true);
        when(credentials.authorize("credential-id", "secret-value", MediaCredentialAction.READ, "tenant/camera"))
                .thenReturn(true);

        assertEquals(204, controller.authorize(publish).getStatusCode().value());
        assertEquals(204, controller.authorize(read).getStatusCode().value());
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

        assertEquals(401, controller.authorize(unsupported).getStatusCode().value());
        assertEquals(401, controller.authorize(wrongProtocol).getStatusCode().value());
        var response = controller.authorize(dependencyFailure);
        assertEquals(401, response.getStatusCode().value());
        assertFalse(dependencyFailure.toString().contains("secret-value"));
        verify(credentials).authorize("credential-id", "secret-value", MediaCredentialAction.READ, "tenant/camera");
        verifyNoMoreInteractions(credentials);
    }

    private static MediaMtxAuthController.AuthRequest request(String action, String protocol, String path) {
        return new MediaMtxAuthController.AuthRequest("credential-id", "secret-value", null,
                "127.0.0.1", action, path, protocol, "connection-id", null, "mediamtx");
    }
}
