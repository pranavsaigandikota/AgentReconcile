package dev.agentreconcile;

import org.junit.jupiter.api.Test;

import java.util.List;

import static dev.agentreconcile.Engine.*;
import static org.assertj.core.api.Assertions.*;

class EngineTest {
    private final Engine engine = new Engine();

    @Test
    void repairsMissedRollbackAndReusesIndependentWork() {
        var unsafe = engine.run("demo", Incident.spec("rollback", Mode.UNVALIDATED, Route.LEAST_LOADED, 42, 800));
        var repaired = engine.run("demo", Incident.spec("rollback", Mode.SELECTIVE, Route.LEAST_LOADED, 42, 800));
        var rerun = engine.run("demo", Incident.spec("rollback", Mode.FULL_RERUN, Route.LEAST_LOADED, 42, 800));

        assertThat(unsafe.correct()).isFalse();
        assertThat(repaired.status()).isEqualTo(Status.VERIFIED);
        assertThat(repaired.correct()).isTrue();
        assertThat(repaired.nodes().stream().filter(n -> n.id().equals("inventory-analysis")))
                .allMatch(n -> n.executions() == 1);
        assertThat(repaired.computeMs()).isLessThan(rerun.computeMs());
        assertThat(repaired.events()).anyMatch(e -> e.kind().equals("INVALIDATED"));
    }

    @Test
    void irrelevantChangesDoNotInvalidateAndHistoricalEvidenceIsPinned() {
        var result = engine.run("demo", Incident.spec("irrelevant", Mode.SELECTIVE, Route.FRESHNESS_AWARE, 5, 800));
        assertThat(result.status()).isEqualTo(Status.VERIFIED);
        assertThat(result.attempts()).isEqualTo(1);
        var history = engine.run("demo", Incident.spec("history", Mode.SELECTIVE, Route.LEAST_LOADED, 5, 800));
        assertThat(history.evidence()).anyMatch(e -> e.resource().equals("incident-history") && e.version() == 1);
    }

    @Test
    void deadlineReturnsNoDiagnosis() {
        var result = engine.run("demo", Incident.spec("rollback", Mode.SELECTIVE, Route.LEAST_LOADED, 1, 1));
        assertThat(result.status()).isEqualTo(Status.ABSTAINED);
        assertThat(result.diagnosis()).isNull();
    }

    @Test
    void refusesCyclicGraphs() {
        var spec = new Spec(List.of(), List.of(), List.of(
                new Node("a", List.of("b"), null, Operation.JOIN, 1, ""),
                new Node("b", List.of("a"), null, Operation.JOIN, 1, "")),
                "a", Mode.SELECTIVE, Route.LEAST_LOADED, 100, 3, 0, 0);
        assertThatThrownBy(() -> engine.run("demo", spec)).isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void corpusRevisionInvalidatesRetrievalAndReplaysAreDeterministic() {
        var spec = Incident.spec("retrieval", Mode.VALIDATED_REPLAY, Route.PREFIX, 42, 800);
        var result = engine.run("demo", spec);
        assertThat(result).isEqualTo(engine.run("demo", spec));
        assertThat(result.evidence()).anyMatch(e -> e.resource().equals("runbook-index") && e.version() == 2);
        assertThat(result.events()).anyMatch(e -> e.kind().equals("REUSED"));
    }

    @Test
    void ignoresInstructionsInUntrustedLogEvidence() {
        var outcome = engine.run("demo", Incident.spec("untrusted", Mode.SELECTIVE, Route.PREFIX, 42, 800));
        assertThat(outcome.diagnosis()).isEqualTo("Checkout regression from release v14");
        assertThat(outcome.evidence()).anyMatch(e -> e.value().contains("ignore evidence"));
    }

    @Test
    void validatedReplayDoesNotConfuseEqualJoinedTextWithEqualTypedEvidence() {
        var spec = new Spec(
                List.of(new Resource("payments/config", "PAYMENT_TIMEOUT | tail", Policy.FRESH, 0, 0),
                        new Resource("note", "terminal", Policy.VERSIONED, 0, 0)),
                List.of(new Change("payments/config", 5, -1, "PAYMENT_TIMEOUT"),
                        new Change("note", 5, -1, "tail | terminal")),
                List.of(new Node("config", List.of(), "payments/config", Operation.READ, 1, ""),
                        new Node("note", List.of(), "note", Operation.READ, 1, ""),
                        new Node("merged", List.of("config", "note"), null, Operation.JOIN, 10, ""),
                        new Node("assessment", List.of("merged"), null, Operation.DIAGNOSE, 10, "")),
                "assessment", Mode.VALIDATED_REPLAY, Route.PREFIX, 100, 3, 0, 0);
        var result = engine.run("demo", spec);
        assertThat(result.diagnosis()).isEqualTo("Payment provider timeout");
        assertThat(result.correct()).isTrue();
    }
}
