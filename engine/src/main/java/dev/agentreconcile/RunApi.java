package dev.agentreconcile;

import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.http.*;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;

import java.util.*;
import java.util.concurrent.Callable;
import java.util.concurrent.Semaphore;

import static dev.agentreconcile.Engine.*;

@RestController
@RequestMapping("/v1")
final class RunApi {
    record IncidentRequest(String scenario, Mode mode, Route routing, Long seed, Long deadlineMs,
                           Integer congestion, Integer changeAtMs) {}

    private final Access access;
    private final LocalRuns runs;
    private final MeterRegistry metrics;
    private final Semaphore slots = new Semaphore(16);

    RunApi(Access access, LocalRuns runs, MeterRegistry metrics) {
        this.access = access;
        this.runs = runs;
        this.metrics = metrics;
    }

    @PostMapping("/incidents")
    Mono<LocalRuns.RunRecord> incident(@RequestHeader HttpHeaders headers, @RequestBody IncidentRequest request) {
        String tenant = tenant(headers);
        return bounded(() -> count(runs.execute(tenant, Objects.requireNonNullElse(request.scenario(), "rollback"), spec(request))));
    }

    @PostMapping("/evaluate")
    Mono<Result> evaluate(@RequestHeader HttpHeaders headers, @RequestBody IncidentRequest request) {
        String tenant = tenant(headers);
        return bounded(() -> new Engine().run(tenant, spec(request)));
    }

    @PostMapping("/runs")
    Mono<LocalRuns.RunRecord> workflow(@RequestHeader HttpHeaders headers, @RequestBody Spec spec) {
        String tenant = tenant(headers);
        return bounded(() -> count(runs.execute(tenant, "custom", spec)));
    }

    @GetMapping("/runs")
    Mono<List<LocalRuns.Summary>> list(@RequestHeader HttpHeaders headers) {
        String tenant = tenant(headers);
        return bounded(() -> runs.list(tenant));
    }

    @GetMapping("/runs/{id}")
    Mono<LocalRuns.RunRecord> run(@RequestHeader HttpHeaders headers, @PathVariable UUID id) {
        String tenant = tenant(headers);
        return bounded(() -> runs.read(tenant, id));
    }

    @PostMapping("/runs/{id}/replay")
    Mono<LocalRuns.RunRecord> replay(@RequestHeader HttpHeaders headers, @PathVariable UUID id) {
        String tenant = tenant(headers);
        return bounded(() -> {
            var original = runs.read(tenant, id);
            return count(runs.execute(tenant, original.scenario(), original.spec()));
        });
    }

    @GetMapping(value = "/runs/{id}/trace", produces = MediaType.APPLICATION_NDJSON_VALUE)
    Flux<Map<String, Object>> trace(@RequestHeader HttpHeaders headers, @PathVariable UUID id) {
        String tenant = tenant(headers);
        return bounded(() -> runs.read(tenant, id)).flatMapMany(run -> Flux.concat(
                Flux.just(Map.<String, Object>of("schemaVersion", 1, "type", "run", "runId", id, "spec", run.spec())),
                Flux.fromIterable(run.result().events()).map(event -> Map.<String, Object>of("type", "event", "event", event)),
                Flux.just(Map.<String, Object>of("type", "result", "result", run.result()))));
    }

    @PostMapping("/runs/{id}/deployment-change")
    Mono<LocalRuns.RunRecord> change(@RequestHeader HttpHeaders headers, @PathVariable UUID id) {
        String tenant = tenant(headers);
        return bounded(() -> runs.changeDeployment(tenant, id));
    }

    @PostMapping("/runs/{id}/approve")
    Mono<LocalRuns.Approval> approve(@RequestHeader HttpHeaders headers, @PathVariable UUID id) {
        String tenant = tenant(headers);
        return bounded(() -> runs.approve(tenant, id, headers.getFirst("Idempotency-Key")));
    }

    private String tenant(HttpHeaders headers) {
        return access.tenant(headers.getFirst(HttpHeaders.AUTHORIZATION));
    }

    private Spec spec(IncidentRequest request) {
        return Incident.spec(Objects.requireNonNullElse(request.scenario(), "rollback"),
                Objects.requireNonNullElse(request.mode(), Mode.SELECTIVE),
                Objects.requireNonNullElse(request.routing(), Route.FRESHNESS_AWARE),
                Objects.requireNonNullElse(request.seed(), 42L), Objects.requireNonNullElse(request.deadlineMs(), 800L),
                Objects.requireNonNullElse(request.congestion(), 45), Objects.requireNonNullElse(request.changeAtMs(), 70));
    }

    private LocalRuns.RunRecord count(LocalRuns.RunRecord run) {
        metrics.counter("agentreconcile.runs", "mode", run.result().mode().name(),
                "status", run.result().status().name()).increment();
        return run;
    }

    private <T> Mono<T> bounded(Callable<T> action) {
        return Mono.fromCallable(() -> {
            if (!slots.tryAcquire()) throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS, "Engine saturated");
            try {
                return action.call();
            } catch (IllegalArgumentException error) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, error.getMessage(), error);
            } finally {
                slots.release();
            }
        }).subscribeOn(Schedulers.boundedElastic());
    }
}
