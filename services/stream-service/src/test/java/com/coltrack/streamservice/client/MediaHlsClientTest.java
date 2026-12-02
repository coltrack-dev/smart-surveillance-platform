package com.coltrack.streamservice.client;

import com.coltrack.streamservice.config.BroadcastProperties;
import com.coltrack.streamservice.config.IngestAgentProperties;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestClient;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withResourceNotFound;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;

class MediaHlsClientTest {

    @Test
    void readinessUsesSuppliedPerCameraReadCredentialForPlaylistAndSegmentRequests() {
        var fixture = client();
        String tenant = "11111111-1111-4111-8111-111111111111";
        String camera = "22222222-2222-4222-8222-222222222222";
        String authorization = "Basic " + java.util.Base64.getEncoder().encodeToString("credential-id:camera-read-secret".getBytes());
        fixture.server.expect(requestTo("http://mediamtx:8888/" + tenant + "/" + camera + "/index.m3u8"))
                .andExpect(header("Authorization", authorization))
                .andRespond(withSuccess("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nmain.m3u8?rendition=1\n",
                        MediaType.parseMediaType("application/vnd.apple.mpegurl")));
        fixture.server.expect(requestTo("http://mediamtx:8888/" + tenant + "/" + camera + "/main.m3u8?rendition=1"))
                .andExpect(header("Authorization", authorization))
                .andRespond(withSuccess("#EXTM3U\n#EXTINF:2,\nsegment.ts?sequence=9\n",
                        MediaType.parseMediaType("application/vnd.apple.mpegurl")));
        fixture.server.expect(requestTo("http://mediamtx:8888/" + tenant + "/" + camera + "/segment.ts?sequence=9"))
                .andExpect(header("Authorization", authorization))
                .andRespond(withSuccess(new byte[]{0x47}, MediaType.parseMediaType("video/mp2t")));

        assertTrue(fixture.client.isReady(java.util.UUID.fromString(tenant), java.util.UUID.fromString(camera),
                "credential-id", "camera-read-secret"));
        fixture.server.verify();
    }

    @Test
    void selectsMediaPlaylistAndLatestSegment() {
        String master = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nmain_stream.m3u8?rendition=1\n";
        String media = "#EXTM3U\n#EXTINF:2.0,\nsegment1.ts?seq=1\n#EXTINF:2.0,\nsegment2.ts?seq=2\n";

        assertEquals(
                "main_stream.m3u8?rendition=1",
                MediaHlsClient.safeReference(master, ".m3u8").orElseThrow()
        );
        assertEquals(
                "segment2.ts?seq=2",
                MediaHlsClient.safeReference(media, ".ts", ".m4s").orElseThrow()
        );
    }

    @Test
    void rejectsExternalAndParentReferences() {
        assertTrue(MediaHlsClient.safeReference("https://example.test/a.m3u8", ".m3u8").isEmpty());
        assertTrue(MediaHlsClient.safeReference("../segment.ts", ".ts").isEmpty());
    }

    @Test
    void resolvesOnlyOneLegacyAliasWhenCanonicalMasterIsMissing() {
        var fixture = client();
        String tenant = "11111111-1111-4111-8111-111111111111";
        String camera = "22222222-2222-4222-8222-222222222222";
        fixture.server.expect(requestTo("http://mediamtx:8888/" + tenant + "/" + camera + "/index.m3u8"))
                .andRespond(withResourceNotFound());
        fixture.server.expect(requestTo("http://mediamtx:8888/" + camera + "/index.m3u8"))
                .andRespond(withSuccess("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nmain.m3u8\n",
                        MediaType.parseMediaType("application/vnd.apple.mpegurl")));
        fixture.server.expect(requestTo("http://mediamtx:8888/" + camera + "/main.m3u8"))
                .andRespond(withSuccess("#EXTM3U\n#EXTINF:2,\nsegment.ts\n",
                        MediaType.parseMediaType("application/vnd.apple.mpegurl")));
        fixture.server.expect(requestTo("http://mediamtx:8888/" + camera + "/segment.ts"))
                .andRespond(withSuccess(new byte[]{0x47}, MediaType.parseMediaType("video/mp2t")));

        assertTrue(fixture.client.isReady(java.util.UUID.fromString(tenant), java.util.UUID.fromString(camera)));
        fixture.server.verify();
    }

    @Test
    void canonicalMasterPinsReadinessAndCannotFallBackForMissingSegment() {
        var fixture = client();
        String tenant = "11111111-1111-4111-8111-111111111111";
        String camera = "22222222-2222-4222-8222-222222222222";
        fixture.server.expect(requestTo("http://mediamtx:8888/" + tenant + "/" + camera + "/index.m3u8"))
                .andRespond(withSuccess("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nmain.m3u8\n",
                        MediaType.parseMediaType("application/vnd.apple.mpegurl")));
        fixture.server.expect(requestTo("http://mediamtx:8888/" + tenant + "/" + camera + "/main.m3u8"))
                .andRespond(withSuccess("#EXTM3U\n#EXTINF:2,\nsegment.ts\n",
                        MediaType.parseMediaType("application/vnd.apple.mpegurl")));
        fixture.server.expect(requestTo("http://mediamtx:8888/" + tenant + "/" + camera + "/segment.ts"))
                .andRespond(withResourceNotFound());

        assertTrue(!fixture.client.isReady(java.util.UUID.fromString(tenant), java.util.UUID.fromString(camera)));
        fixture.server.verify();
    }

    private static Fixture client() {
        RestClient.Builder builder = RestClient.builder();
        MockRestServiceServer server = MockRestServiceServer.bindTo(builder).build();
        IngestAgentProperties ingest = new IngestAgentProperties();
        ingest.setInternalHlsBaseUrl("http://mediamtx:8888");
        BroadcastProperties broadcast = new BroadcastProperties();
        broadcast.setMediaReadUsername("reader");
        broadcast.setMediaReadPassword("reader-password");
        return new Fixture(new MediaHlsClient(builder, ingest, broadcast), server);
    }

    private record Fixture(MediaHlsClient client, MockRestServiceServer server) {}
}
