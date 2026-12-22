package dev.agentreconcile;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

import java.io.IOException;
import java.nio.file.*;
import java.time.Instant;
import java.util.*;
import java.util.function.UnaryOperator;
import java.util.regex.Pattern;

import static dev.agentreconcile.Engine.*;

/** Single-engine store. A run, its simulated world, and its approval receipts share one atomic file. */
@Component
final class LocalRuns {
    record Approval(String key, String principal, String action, long deploymentVersion, String at) {}
    record RunRecord(UUID id, String createdAt, String scenario, Spec spec, Result result,
                     long deploymentVersion, List<Approval> approvals) {}
    record Summary(UUID id, String createdAt, String scenario, Status status, Mode mode,
                   long elapsedMs, String diagnosis) {}

    private final Engine engine = new Engine();
    private final ObjectMapper json;
    private final Path directory;
    private final PostgresRuns database;
    private final Object[] locks = new Object[64];
    private static final Pattern RUN_FILE = Pattern.compile("[0-9a-f-]{36}\\.json");

    LocalRuns(ObjectMapper json, @Value("${AR_RUN_DIR:.agentreconcile/runs}") String directory, PostgresRuns database) {
        this.json = json;
        this.directory = Path.of(directory);
        this.database = database;
        Arrays.setAll(locks, ignored -> new Object());
    }

    RunRecord execute(String tenant, String scenario, Spec spec) throws IOException {
        var result = engine.run(tenant, spec);
        long latest = spec.resources().stream().anyMatch(r -> r.key().equals("checkout/deployment")) ? 1 : 0;
        latest += spec.changes().stream().distinct().filter(c -> c.resource().equals("checkout/deployment")
                && c.atMs() <= result.elapsedMs()).count();
        var run = new RunRecord(UUID.randomUUID(), Instant.now().toString(), scenario, spec, result, latest, List.of());
        if (database.enabled()) database.insert(tenant, run);
        else write(tenant, run);
        return run;
    }

    RunRecord read(String tenant, UUID id) throws IOException {
        if (database.enabled()) return database.read(tenant, id);
        try {
            return json.readValue(path(tenant, id).toFile(), RunRecord.class);
        } catch (java.io.FileNotFoundException error) {
            if (Files.notExists(path(tenant, id))) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Run not found");
            throw error;
        }
    }

    List<Summary> list(String tenant) throws IOException {
        if (database.enabled()) return database.list(tenant).stream().map(LocalRuns::summary).toList();
        var tenantPath = directory.resolve(tenant);
        if (Files.notExists(tenantPath)) return List.of();
        List<Path> files;
        try (var entries = Files.list(tenantPath)) {
            files = entries.filter(p -> RUN_FILE.matcher(p.getFileName().toString()).matches())
                    .sorted(Comparator.comparingLong(p -> -p.toFile().lastModified())).limit(40).toList();
        }
        var summaries = new ArrayList<Summary>();
        for (Path path : files) {
            var run = json.readValue(path.toFile(), RunRecord.class);
            summaries.add(summary(run));
        }
        return List.copyOf(summaries);
    }

    RunRecord changeDeployment(String tenant, UUID id) throws IOException {
        return update(tenant, id, run -> {
            if (run.scenario().equals("custom")) throw new ResponseStatusException(HttpStatus.CONFLICT, "Incident runs only");
            return new RunRecord(id, run.createdAt(), run.scenario(), run.spec(), run.result(),
                    run.deploymentVersion() + 1, run.approvals());
        });
    }

    Approval approve(String tenant, UUID id, String key) throws IOException {
        if (key == null || !key.matches("[A-Za-z0-9_.:-]{1,128}"))
            throw new IllegalArgumentException("A valid Idempotency-Key header is required");
        var updated = update(tenant, id, run -> {
            for (Approval approval : run.approvals()) if (approval.key().equals(key)) return run;
            if (!run.approvals().isEmpty()) throw new ResponseStatusException(HttpStatus.CONFLICT, "Action already recorded");
            var deployment = run.result().evidence().stream()
                    .filter(e -> e.resource().equals("checkout/deployment")).findFirst();
            if (run.scenario().equals("custom") || run.result().status() != Status.VERIFIED || !run.result().fresh()
                    || deployment.isEmpty() || deployment.get().version() != run.deploymentVersion()) {
                throw new ResponseStatusException(HttpStatus.CONFLICT, "Action requires verified current deployment evidence");
            }
            var approval = new Approval(key, tenant, "record-simulated-remediation", run.deploymentVersion(), Instant.now().toString());
            return new RunRecord(id, run.createdAt(), run.scenario(), run.spec(), run.result(),
                    run.deploymentVersion(), List.of(approval));
        });
        return updated.approvals().getFirst();
    }

    private RunRecord update(String tenant, UUID id, UnaryOperator<RunRecord> action) throws IOException {
        if (database.enabled()) return database.update(tenant, id, action);
        synchronized (lock(id)) {
            var original = read(tenant, id);
            var updated = action.apply(original);
            if (updated != original) write(tenant, updated);
            return updated;
        }
    }

    private static Summary summary(RunRecord run) {
        var result = run.result();
        return new Summary(run.id(), run.createdAt(), run.scenario(), result.status(), result.mode(),
                result.elapsedMs(), result.diagnosis());
    }

    private Object lock(UUID id) {
        return locks[Math.floorMod(id.hashCode(), locks.length)];
    }

    private Path path(String tenant, UUID id) {
        return directory.resolve(tenant).resolve(id + ".json");
    }

    private void write(String tenant, RunRecord run) throws IOException {
        var target = path(tenant, run.id());
        Files.createDirectories(target.getParent());
        var temporary = Files.createTempFile(target.getParent(), ".run-", ".tmp");
        try {
            json.writeValue(temporary.toFile(), run);
            Files.move(temporary, target, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        } finally {
            Files.deleteIfExists(temporary);
        }
    }
}
