package dev.agentreconcile;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;

import java.nio.file.Path;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class ApiTest {
    @TempDir static Path runDirectory;
    @LocalServerPort int port;

    @DynamicPropertySource
    static void settings(DynamicPropertyRegistry props) {
        props.add("AR_RUN_DIR", () -> runDirectory.toString());
        props.add("AR_TOKENS", () -> "alice=alice-test-token-01,bob=bob-test-token-02");
        props.add("AR_DB_URL", () -> "");
    }

    @Test
    void enforcesTenantIsolationAndIdempotentApproval() {
        var alice = client("alice-test-token-01");
        var bob = client("bob-test-token-02");
        String id = create(alice);
        bob.get().uri("/v1/runs/" + id).exchange().expectStatus().isNotFound();
        bob.get().uri("/v1/runs/" + id + "/trace").exchange().expectStatus().isNotFound();
        bob.post().uri("/v1/runs/" + id + "/replay").exchange().expectStatus().isNotFound();
        client("wrong").get().uri("/v1/runs/" + id).exchange().expectStatus().isUnauthorized();
        String first = approve(alice, id);
        assertThat(approve(alice, id)).isEqualTo(first);
    }

    @Test
    void rejectsApprovalAfterDeploymentChangesAndPreservesDeterministicReplay() {
        var alice = client("alice-test-token-01");
        String id = create(alice);
        alice.post().uri("/v1/runs/" + id + "/deployment-change").exchange().expectStatus().isOk();
        alice.post().uri("/v1/runs/" + id + "/approve").header("Idempotency-Key", "action-1")
                .exchange().expectStatus().isEqualTo(409);
        alice.post().uri("/v1/runs/" + id + "/replay").exchange().expectStatus().isOk()
                .expectBody().jsonPath("$.id").value(replayId -> assertThat(replayId).isNotEqualTo(id))
                .jsonPath("$.result.diagnosis").isEqualTo("Checkout healthy after rollback");
    }

    @Test
    void emitsOpenAiCompatibleSse() {
        var response = client("alice-test-token-01").post().uri("/v1/chat/completions")
                .bodyValue(Map.of("model", "synthetic", "stream", true, "messages",
                        java.util.List.of(Map.of("role", "user", "content", "hello"))))
                .exchange().expectStatus().isOk().expectHeader().contentTypeCompatibleWith("text/event-stream")
                .expectHeader().exists("X-AR-Replica").expectBody(String.class).returnResult().getResponseBody();
        assertThat(response).contains("chat.completion.chunk", "[DONE]");
    }

    private WebTestClient client(String token) {
        return WebTestClient.bindToServer().baseUrl("http://127.0.0.1:" + port)
                .defaultHeader("Authorization", "Bearer " + token).build();
    }

    private String create(WebTestClient client) {
        var response = client.post().uri("/v1/incidents").bodyValue(Map.of("scenario", "rollback"))
                .exchange().expectStatus().isOk().expectBody(Map.class).returnResult().getResponseBody();
        assertThat(response).isNotNull();
        return (String) response.get("id");
    }

    private String approve(WebTestClient client, String id) {
        return client.post().uri("/v1/runs/" + id + "/approve").header("Idempotency-Key", "action-1")
                .exchange().expectStatus().isOk().expectBody(String.class).returnResult().getResponseBody();
    }
}
