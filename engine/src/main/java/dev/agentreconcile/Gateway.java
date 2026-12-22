package dev.agentreconcile;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.buffer.DataBuffer;
import org.springframework.http.*;
import org.springframework.http.server.reactive.ServerHttpResponse;
import org.springframework.stereotype.Component;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.*;

@RestController
final class Gateway {
    private final Access access;
    private final ObjectMapper json;
    private final WebClient http = WebClient.builder().build();
    private final Pool pool;
    private final String upstreamKey;

    Gateway(Access access, ObjectMapper json, Pool pool, @Value("${AR_UPSTREAM_KEY:}") String upstreamKey) {
        this.access = access;
        this.json = json;
        this.pool = pool;
        this.upstreamKey = upstreamKey;
    }

    @PostMapping("/v1/chat/completions")
    Mono<Void> chat(@RequestHeader HttpHeaders headers, @RequestBody JsonNode body, ServerHttpResponse response) {
        String tenant = access.tenant(headers.getFirst(HttpHeaders.AUTHORIZATION));
        if (!body.isObject() || !body.path("model").isTextual() || body.path("model").asText().isBlank()
                || !body.path("messages").isArray() || body.path("messages").isEmpty())
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "model and messages required");
        String strategy = Objects.requireNonNullElse(headers.getFirst("X-Route"), "LEAST_LOADED");
        if (!Set.of("LEAST_LOADED", "ROUND_ROBIN", "STICKY").contains(strategy))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Unsupported gateway routing policy");
        String session = headers.getFirst("X-Session");
        if (session != null && session.length() > 128)
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Session identifier too long");
        boolean background = "background".equals(headers.getFirst("X-Work-Class"));
        return Mono.defer(() -> {
            var replica = pool.acquire(tenant, strategy, session, background);
            var lease = Mono.just(replica);
            return Mono.usingWhen(lease, selected -> exchange(selected, body, response, background),
                    selected -> Mono.fromRunnable(() -> pool.release(tenant, selected, background)),
                    (selected, error) -> Mono.fromRunnable(() -> pool.release(tenant, selected, background)),
                    selected -> Mono.fromRunnable(() -> pool.release(tenant, selected, background)));
        });
    }

    private Mono<Void> exchange(Pool.Replica replica, JsonNode body, ServerHttpResponse response, boolean background) {
        response.getHeaders().set("X-AR-Replica", replica.id);
        if (replica.uri == null) return synthetic(body, response);
        return http.post().uri(replica.uri).contentType(MediaType.APPLICATION_JSON)
                .headers(headers -> {
                    if (!upstreamKey.isBlank()) headers.setBearerAuth(upstreamKey);
                }).bodyValue(body).exchangeToMono(upstream -> {
                    if (upstream.statusCode().is5xxServerError()) pool.failed(replica);
                    response.setStatusCode(upstream.statusCode());
                    upstream.headers().contentType().ifPresent(response.getHeaders()::setContentType);
                    Flux<DataBuffer> bytes = upstream.bodyToFlux(DataBuffer.class);
                    if (body.path("stream").asBoolean(false)) return response.writeAndFlushWith(bytes.map(Mono::just));
                    return response.writeWith(bytes);
                }).timeout(Duration.ofSeconds(background ? 120 : 45))
                .doOnError(error -> pool.failed(replica));
    }

    private Mono<Void> synthetic(JsonNode request, ServerHttpResponse response) {
        boolean stream = request.path("stream").asBoolean(false);
        String id = "chatcmpl-" + UUID.randomUUID();
        long created = System.currentTimeMillis() / 1000;
        String model = request.path("model").asText();
        String fixture = "AgentReconcile synthetic gateway response.";
        if (stream) {
            response.getHeaders().setContentType(MediaType.TEXT_EVENT_STREAM);
            var chunk = Map.of("id", id, "object", "chat.completion.chunk", "model", model, "created", created,
                    "choices", List.of(Map.of("index", 0, "delta", Map.of("role", "assistant", "content", fixture))));
            var stop = Map.of("id", id, "object", "chat.completion.chunk", "model", model, "created", created,
                    "choices", List.of(Map.of("index", 0, "delta", Map.of(), "finish_reason", "stop")));
            return response.writeAndFlushWith(Flux.just(chunk, stop)
                    .map(value -> "data: " + encode(value) + "\n\n")
                    .concatWithValues("data: [DONE]\n\n")
                    .map(value -> Mono.just(buffer(response, value))));
        }
        response.getHeaders().setContentType(MediaType.APPLICATION_JSON);
        var payload = Map.of("id", id, "object", "chat.completion", "model", model, "created", created,
                "choices", List.of(Map.of("index", 0, "finish_reason", "stop",
                        "message", Map.of("role", "assistant", "content", fixture))));
        return response.writeWith(Mono.just(buffer(response, encode(payload))));
    }

    private String encode(Object value) {
        return json.valueToTree(value).toString();
    }

    private static DataBuffer buffer(ServerHttpResponse response, String text) {
        return response.bufferFactory().wrap(text.getBytes(StandardCharsets.UTF_8));
    }

    @Component
    static final class Pool {
        private static final int PER_REPLICA = 6;
        private static final int PER_TENANT = 4;
        private final List<Replica> replicas = new ArrayList<>();
        private final Map<String, Integer> active = new HashMap<>();
        private final SequencedMap<String, Replica> affinity = new LinkedHashMap<>();
        private int cursor;

        private static final class Replica {
            final String id;
            final URI uri;
            int busy;
            int background;
            long cooldownUntil;

            Replica(String id, URI uri) {
                this.id = id;
                this.uri = uri;
            }
        }

        Pool(@Value("${AR_UPSTREAMS:}") String upstreams) {
            if (upstreams.isBlank()) {
                for (int i = 1; i <= 3; i++) replicas.add(new Replica("synthetic-" + i, null));
                return;
            }
            for (String upstream : upstreams.split(",")) {
                var uri = URI.create(upstream.strip().replaceAll("/+$", "") + "/chat/completions");
                if (!Set.of("https", "http").contains(uri.getScheme()) || uri.getHost() == null
                        || uri.getUserInfo() != null || uri.getQuery() != null || uri.getFragment() != null)
                    throw new IllegalArgumentException("AR_UPSTREAMS requires HTTP(S) base URLs");
                replicas.add(new Replica("upstream-" + (replicas.size() + 1), uri));
            }
        }

        synchronized Replica acquire(String tenant, String strategy, String session, boolean background) {
            if (active.getOrDefault(tenant, 0) >= PER_TENANT)
                throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS, "Tenant inference limit reached");
            long time = System.nanoTime();
            var eligible = replicas.stream().filter(r -> r.busy < PER_REPLICA
                    && (!background || r.background < PER_REPLICA - 2)
                    && (r.cooldownUntil == 0 || time - r.cooldownUntil >= 0)).toList();
            if (eligible.isEmpty()) throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS, "No available inference slot");
            String key = tenant + "/" + session;
            Replica chosen = affinity.get(key);
            if (!strategy.equals("STICKY") || session == null || chosen == null || !eligible.contains(chosen)
                    || chosen.busy >= PER_REPLICA - 1) {
                chosen = strategy.equals("ROUND_ROBIN") ? eligible.get(Math.floorMod(cursor++, eligible.size()))
                        : eligible.stream().min(Comparator.comparingInt(r -> r.busy)).orElseThrow();
            }
            if (session != null && strategy.equals("STICKY")) {
                affinity.remove(key);
                affinity.put(key, chosen);
                if (affinity.size() > 1024) affinity.pollFirstEntry();
            }
            chosen.busy++;
            if (background) chosen.background++;
            active.merge(tenant, 1, Integer::sum);
            return chosen;
        }

        synchronized void release(String tenant, Replica replica, boolean background) {
            replica.busy--;
            if (background) replica.background--;
            active.computeIfPresent(tenant, (key, count) -> count <= 1 ? null : count - 1);
        }

        synchronized void failed(Replica replica) {
            replica.cooldownUntil = System.nanoTime() + Duration.ofSeconds(5).toNanos();
        }
    }
}
