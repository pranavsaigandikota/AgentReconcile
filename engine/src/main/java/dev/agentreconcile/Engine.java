package dev.agentreconcile;

import java.util.*;

/** Executes a bounded graph against an isolated, deterministic source timeline. */
public final class Engine {
    public enum Policy { HISTORICAL, BOUNDED, VERSIONED, FRESH }
    public enum Mode { UNVALIDATED, TTL, FULL_RERUN, VALIDATED_REPLAY, SELECTIVE }
    public enum Route { ROUND_ROBIN, LEAST_LOADED, STICKY, PREFIX, FRESHNESS_AWARE }
    public enum Operation { READ, JOIN, DIAGNOSE }
    public enum Status { VERIFIED, UNVERIFIED, ABSTAINED }

    public record Resource(String key, String value, Policy policy, long maxAgeMs, long asOfMs) {}
    public record Change(String resource, long atMs, long deliveryMs, String value) {}
    public record Node(String id, List<String> after, String resource, Operation operation, long costMs, String prefix) {}
    public record Spec(List<Resource> resources, List<Change> changes, List<Node> nodes, String output,
                       Mode mode, Route routing, long deadlineMs, int maxAttempts, long seed, int congestion) {}
    public record Evidence(String resource, long version, String value, long observedMs, Policy policy, long asOfMs) {}
    public record Event(long atMs, String kind, String subject, String detail) {}
    public record NodeResult(String id, List<String> after, String resource, String value, int executions,
                             int reuses, long durationMs, List<Evidence> evidence) {}
    public record Decision(String node, String replica, long queuedMs, long serviceMs, boolean prefixHint,
                           double changeRatePerMs, long deadlineSlackMs, long freshnessSlackMs, long criticalPathMs) {}
    public record Result(int schemaVersion, String tenant, long seed, Mode mode, Route routing, Status status,
                         String diagnosis, String groundTruth, boolean correct, boolean fresh, boolean onTime,
                         long deadlineMs, long elapsedMs, int attempts, long computeMs, List<Evidence> evidence,
                         List<NodeResult> nodes, List<Event> events, List<Decision> decisions) {}

    private record Snapshot(long version, String value) {}
    private record Value(String payload, List<String> inputs, List<Evidence> evidence) {}
    private static final class Work {
        int executions;
        int reuses;
        long duration;
    }

    public Result run(String tenant, Spec spec) {
        return new Run(tenant, spec).execute();
    }

    private static final class Run {
        private final String tenant;
        private final Spec spec;
        private final List<Node> order;
        private final Map<String, Resource> resources = new LinkedHashMap<>();
        private final Map<String, List<Change>> timeline = new HashMap<>();
        private final Map<String, Value> cache = new HashMap<>();
        private final Map<String, Work> work = new HashMap<>();
        private final Map<String, Long> criticalPaths = new HashMap<>();
        private final List<Change> deliveries;
        private final List<Event> events = new ArrayList<>();
        private final List<Decision> decisions = new ArrayList<>();
        private final Router router;
        private int delivered;
        private int reconciled;
        private int attempts;
        private long now;
        private long compute;

        Run(String tenant, Spec spec) {
            this.tenant = tenant;
            this.spec = spec;
            require(spec != null && spec.resources() != null && spec.nodes() != null && spec.changes() != null,
                    "A workflow, resources, nodes and changes are required");
            require(spec.resources().size() <= 128 && spec.nodes().size() <= 128 && spec.changes().size() <= 2048,
                    "Workflow limits exceeded");
            require(spec.mode() != null && spec.routing() != null && spec.maxAttempts() >= 1 && spec.maxAttempts() <= 12
                    && spec.deadlineMs() >= 1 && spec.deadlineMs() <= 120_000
                    && spec.congestion() >= 0 && spec.congestion() <= 100, "Invalid execution settings");
            for (Resource resource : spec.resources()) {
                require(resource != null && name(resource.key()) && shortText(resource.value(), 512)
                        && resource.policy() != null && resource.maxAgeMs() >= 0 && resource.maxAgeMs() <= 120_000
                        && resource.asOfMs() == 0, "Invalid resource (historical snapshots are pinned at t=0)");
                require(resources.putIfAbsent(resource.key(), resource) == null, "Duplicate resource");
                timeline.put(resource.key(), new ArrayList<>());
            }
            var uniqueChanges = new HashSet<Change>();
            for (Change change : spec.changes()) {
                require(change != null && resources.containsKey(change.resource()) && shortText(change.value(), 512)
                        && change.atMs() > 0 && change.atMs() <= 120_000
                        && (change.deliveryMs() == -1 || change.deliveryMs() >= change.atMs())
                        && change.deliveryMs() <= 240_000, "Invalid resource change");
                if (!uniqueChanges.add(change)) continue;
                timeline.get(change.resource()).add(change);
            }
            for (List<Change> changes : timeline.values()) {
                changes.sort(Comparator.comparingLong(Change::atMs));
                for (int i = 1; i < changes.size(); i++) {
                    require(changes.get(i - 1).atMs() != changes.get(i).atMs(),
                            "Ambiguous writes to the same resource at the same logical time");
                }
            }
            deliveries = spec.changes().stream().distinct().filter(c -> c.deliveryMs() >= 0)
                    .sorted(Comparator.comparingLong(Change::deliveryMs)).toList();
            order = order(spec);
            router = new Router(spec.seed(), spec.congestion());
            for (Node node : order.reversed()) {
                long downstream = criticalPaths.getOrDefault(node.id(), 0L) + node.costMs();
                node.after().forEach(parent -> criticalPaths.merge(parent, downstream, Math::max));
                work.put(node.id(), new Work());
            }
        }

        Result execute() {
            for (attempts = 1; attempts <= spec.maxAttempts(); attempts++) {
                if (spec.mode() == Mode.FULL_RERUN) cache.clear();
                List<Evidence> stale = List.of();
                for (Node node : order) {
                    if (spec.mode() == Mode.SELECTIVE && reconciled < delivered) {
                        stale = signaledStale();
                        if (!stale.isEmpty()) break;
                    }
                    if (!step(node)) return finish(Status.ABSTAINED, null, "Deadline exhausted");
                }
                if (stale.isEmpty()) {
                    var output = cache.get(spec.output());
                    if (spec.mode() == Mode.UNVALIDATED) return finish(Status.UNVERIFIED, output, "Validation disabled");
                    stale = output.evidence().stream().filter(e -> !valid(e)).toList();
                    if (stale.isEmpty()) return finish(Status.VERIFIED, output, "Evidence satisfies policy at release");
                }
                recordInvalidation(stale);
                if (attempts == spec.maxAttempts()) return finish(Status.ABSTAINED, null, "Repair attempts exhausted");
                if (spec.mode() != Mode.FULL_RERUN && spec.mode() != Mode.VALIDATED_REPLAY) {
                    invalidate(stale);
                }
            }
            throw new IllegalStateException("Execution exceeded attempt limit");
        }

        private List<Evidence> signaledStale() {
            var signaled = new HashSet<String>();
            deliveries.subList(reconciled, delivered).forEach(change -> signaled.add(change.resource()));
            reconciled = delivered;
            var observed = order.stream().filter(node -> node.operation() == Operation.READ)
                    .map(node -> cache.get(node.id())).filter(Objects::nonNull)
                    .flatMap(value -> value.evidence().stream()).distinct().toList();
            if (observed.stream().noneMatch(e -> signaled.contains(e.resource()) && !valid(e))) return List.of();
            // Reconcile the observed cut once an event proves that repair is necessary.
            return observed.stream().filter(e -> !valid(e)).toList();
        }

        private void recordInvalidation(List<Evidence> stale) {
            stale.forEach(e -> events.add(new Event(now, "INVALIDATED", e.resource(),
                    "Observed v%d, source v%d; refreshing dependent work".formatted(e.version(), current(e.resource()).version()))));
        }

        private void invalidate(List<Evidence> stale) {
            var keys = new HashSet<String>();
            stale.forEach(e -> keys.add(e.resource()));
            var affected = new HashSet<String>();
            for (Node node : order) {
                if (keys.contains(node.resource()) || node.after().stream().anyMatch(affected::contains)) {
                    affected.add(node.id());
                    cache.remove(node.id());
                }
            }
        }

        private boolean step(Node node) {
            var previous = cache.get(node.id());
            var stats = work.get(node.id());
            var predecessors = node.after().stream().map(cache::get).toList();
            var inputs = predecessors.stream().map(Value::payload).toList();
            var evidence = collect(predecessors);
            boolean read = node.operation() == Operation.READ;
            boolean replay = spec.mode() == Mode.VALIDATED_REPLAY;
            boolean sameComputeInputs = previous != null && previous.inputs().equals(inputs)
                    && (node.operation() != Operation.DIAGNOSE
                        || previous.payload().equals(diagnosis(evidence)));
            if (previous != null && (!read && sameComputeInputs
                    || read && !replay && valid(previous.evidence().getFirst()))) {
                stats.reuses++;
                if (!read) cache.put(node.id(), new Value(previous.payload(), inputs, evidence));
                events.add(new Event(now, "REUSED", node.id(), "Retained result"));
                return true;
            }
            long started = now;
            Snapshot snapshot = null;
            Resource resource = null;
            long service = node.costMs();
            long wait = 0;
            if (read) {
                resource = resources.get(node.resource());
                snapshot = current(resource.key());
            } else if (!node.prefix().isEmpty()) {
                var decision = router.route(spec.routing(), node, now, spec.deadlineMs(), evidence,
                        rate(evidence), criticalPaths.getOrDefault(node.id(), 0L), resources);
                decisions.add(decision);
                wait = decision.queuedMs();
                service = decision.serviceMs();
            }
            if (now + wait + service > spec.deadlineMs()) {
                advance(spec.deadlineMs());
                return false;
            }
            advance(now + wait + service);
            String value;
            if (read) {
                value = snapshot.value();
                evidence = List.of(new Evidence(resource.key(), snapshot.version(), value, started,
                        resource.policy(), resource.policy() == Policy.HISTORICAL ? resource.asOfMs() : -1));
            } else {
                value = evaluate(node.operation(), inputs, evidence);
                if (!node.prefix().isEmpty()) compute += service;
            }
            stats.executions++;
            stats.duration += now - started;
            cache.put(node.id(), new Value(value, inputs, evidence));
            events.add(new Event(now, read ? "OBSERVED" : "EXECUTED", node.id(),
                    read ? node.resource() + " v" + snapshot.version() : "Computed from " + String.join(", ", node.after())));
            return true;
        }

        private Snapshot current(String key) {
            var resource = resources.get(key);
            long at = resource.policy() == Policy.HISTORICAL ? resource.asOfMs() : now;
            long version = 1;
            String value = resource.value();
            for (Change change : timeline.get(key)) {
                if (change.atMs() > at) break;
                version++;
                value = change.value();
            }
            return new Snapshot(version, value);
        }

        private boolean valid(Evidence evidence) {
            var resource = resources.get(evidence.resource());
            return switch (resource.policy()) {
                case HISTORICAL -> true;
                case BOUNDED -> now - evidence.observedMs() <= resource.maxAgeMs();
                case VERSIONED, FRESH -> spec.mode() == Mode.TTL && resource.policy() != Policy.FRESH
                        ? now - evidence.observedMs() <= resource.maxAgeMs()
                        : current(resource.key()).version() == evidence.version();
            };
        }

        private double rate(List<Evidence> evidence) {
            var keys = new HashSet<String>();
            evidence.stream().filter(e -> e.policy() != Policy.HISTORICAL).forEach(e -> keys.add(e.resource()));
            return deliveries.subList(0, delivered).stream().filter(c -> keys.contains(c.resource())).count()
                    / (100.0 + now);
        }

        private void advance(long target) {
            while (delivered < deliveries.size() && deliveries.get(delivered).deliveryMs() <= target) {
                var change = deliveries.get(delivered++);
                events.add(new Event(change.deliveryMs(), "CHANGE_EVENT", change.resource(),
                        "Source write at +" + change.atMs() + " ms"));
            }
            now = target;
        }

        private Result finish(Status status, Value output, String detail) {
            var truth = new HashMap<String, Value>();
            for (Node node : order) {
                if (node.operation() == Operation.READ) {
                    var latest = current(node.resource());
                    var resource = resources.get(node.resource());
                    truth.put(node.id(), new Value(latest.value(), List.of(), List.of(new Evidence(resource.key(),
                            latest.version(), latest.value(), now, resource.policy(), resource.asOfMs()))));
                } else {
                    var predecessors = node.after().stream().map(truth::get).toList();
                    var inputs = predecessors.stream().map(Value::payload).toList();
                    var evidence = collect(predecessors);
                    truth.put(node.id(), new Value(evaluate(node.operation(), inputs, evidence), inputs, evidence));
                }
            }
            String reference = truth.get(spec.output()).payload();
            var eventsCopy = new ArrayList<>(events);
            eventsCopy.add(new Event(now, status.name(), spec.output(), detail));
            List<Evidence> evidence = output == null ? List.of() : output.evidence();
            boolean fresh = output != null && evidence.stream().allMatch(e -> current(e.resource()).version() == e.version());
            var nodes = order.stream().map(node -> {
                var value = cache.get(node.id());
                var stats = work.get(node.id());
                return new NodeResult(node.id(), node.after(), node.resource(), value == null ? null : value.payload(),
                        stats.executions, stats.reuses, stats.duration, value == null ? List.of() : value.evidence());
            }).toList();
            return new Result(1, tenant, spec.seed(), spec.mode(), spec.routing(), status,
                    output == null ? null : output.payload(), reference,
                    output != null && output.payload().equals(reference), fresh,
                    output != null && now <= spec.deadlineMs(), spec.deadlineMs(), now, attempts,
                    compute, evidence, nodes, List.copyOf(eventsCopy), List.copyOf(decisions));
        }

        private List<Node> order(Spec spec) {
            var byId = new LinkedHashMap<String, Node>();
            for (Node node : spec.nodes()) {
                require(node != null && name(node.id()) && node.after() != null && node.after().size() <= 16
                        && node.operation() != null && shortText(node.prefix(), 64)
                        && node.costMs() >= 1 && node.costMs() <= 60_000, "Invalid graph node");
                require(byId.putIfAbsent(node.id(), node) == null, "Duplicate node");
                if (node.operation() == Operation.READ) {
                    require(resources.containsKey(node.resource()) && node.after().isEmpty() && node.prefix().isEmpty(),
                            "Read nodes require a resource and no predecessor or model");
                } else {
                    require(node.resource() == null && !node.after().isEmpty(), "Compute nodes require predecessors");
                }
            }
            require(byId.containsKey(spec.output()), "Unknown output node");
            var visited = new HashSet<String>();
            var active = new HashSet<String>();
            var ordered = new ArrayList<Node>();
            visit(spec.output(), byId, visited, active, ordered);
            require(visited.size() == byId.size(), "Every node must contribute to the output");
            return List.copyOf(ordered);
        }
    }

    private static void visit(String id, Map<String, Node> graph, Set<String> visited, Set<String> active, List<Node> order) {
        if (visited.contains(id)) return;
        require(graph.containsKey(id), "Unknown predecessor");
        require(active.add(id), "Cycles require explicit unrolling");
        var node = graph.get(id);
        node.after().forEach(parent -> visit(parent, graph, visited, active, order));
        active.remove(id);
        visited.add(id);
        order.add(node);
    }

    private static List<Evidence> collect(List<Value> values) {
        var result = new LinkedHashSet<Evidence>();
        values.forEach(value -> result.addAll(value.evidence()));
        return List.copyOf(result);
    }

    private static String evaluate(Operation operation, List<String> inputs, List<Evidence> evidence) {
        if (operation == Operation.DIAGNOSE) return diagnosis(evidence);
        var combined = String.join(" | ", inputs);
        require(combined.length() <= 65_536, "Combined node output exceeds the workflow limit");
        return combined;
    }

    private static String diagnosis(List<Evidence> evidence) {
        if (signal(evidence, "payments/config", "PAYMENT_TIMEOUT")) return "Payment provider timeout";
        if (signal(evidence, "inventory/traces", "INVENTORY_DOWN")) return "Inventory dependency degraded";
        if (signal(evidence, "checkout/deployment", "release=v14; BAD_RELEASE")) return "Checkout regression from release v14";
        return "Checkout healthy after rollback";
    }

    private static boolean signal(List<Evidence> evidence, String key, String value) {
        return evidence.stream().anyMatch(e -> e.resource().equals(key) && e.value().equals(value));
    }

    private static boolean name(String value) {
        return value != null && value.matches("[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,95}");
    }

    private static boolean shortText(String value, int max) {
        return value != null && value.length() <= max;
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new IllegalArgumentException(message);
    }
}
