package dev.agentreconcile;

import java.util.*;

import static dev.agentreconcile.Engine.*;

/** Logical-time replica model. Prefix discounts and background work are simulation inputs. */
final class Router {
    private static final int REPLICAS = 3;
    private final int[] backgroundMs = new int[REPLICAS];
    private final List<LinkedHashSet<String>> prefixes = new ArrayList<>();
    private int sequence;
    private int sticky = -1;

    Router(long seed, int congestion) {
        var random = new SplittableRandom(seed);
        for (int i = 0; i < REPLICAS; i++) {
            backgroundMs[i] = random.nextInt(congestion + 1);
            prefixes.add(new LinkedHashSet<>());
        }
        prefixes.getFirst().add("checkout");
        prefixes.get(1).add("inventory");
        prefixes.get(2).add("payments");
    }

    Decision route(Route strategy, Node node, long now, long deadline, List<Evidence> evidence,
                   double rate, long downstream, Map<String, Resource> resources) {
        var candidates = new ArrayList<Decision>();
        long freshness = evidence.stream().filter(e -> e.policy() == Policy.BOUNDED)
                .mapToLong(e -> resources.get(e.resource()).maxAgeMs() - (now - e.observedMs()))
                .min().orElse(deadline - now);
        for (int i = 0; i < REPLICAS; i++) {
            int queue = Math.max(0, backgroundMs[i] - (int) now);
            boolean warm = prefixes.get(i).contains(node.prefix());
            long service = warm ? Math.max(1, Math.round(node.costMs() * .65)) : node.costMs();
            candidates.add(new Decision(node.id(), "replica-" + (i + 1), queue, service, warm, rate,
                    deadline - now, freshness, downstream));
        }
        Comparator<Decision> load = Comparator.comparingLong(Decision::queuedMs);
        Comparator<Decision> time = Comparator.comparingLong(d -> d.queuedMs() + d.serviceMs());
        int chosen = switch (strategy) {
            case ROUND_ROBIN -> sequence % REPLICAS;
            case LEAST_LOADED -> candidates.indexOf(candidates.stream().min(load).orElseThrow());
            case STICKY -> sticky >= 0 && candidates.get(sticky).queuedMs() <= 25 ? sticky
                    : candidates.indexOf(candidates.stream().min(load).orElseThrow());
            case PREFIX -> candidates.indexOf(candidates.stream().min(time).orElseThrow());
            case FRESHNESS_AWARE -> candidates.indexOf(candidates.stream().min(Comparator.comparingDouble(d -> {
                long latency = d.queuedMs() + d.serviceMs();
                long overDeadline = Math.max(0, latency + downstream - d.deadlineSlackMs());
                long overFreshness = Math.max(0, latency + downstream - d.freshnessSlackMs());
                double queuedInvalidationRisk = -Math.expm1(-rate * d.queuedMs());
                return latency + 3 * overDeadline + 2 * overFreshness
                        + queuedInvalidationRisk * (d.serviceMs() + downstream);
            })).orElseThrow());
        };
        sticky = chosen;
        sequence++;
        var cache = prefixes.get(chosen);
        cache.remove(node.prefix());
        cache.add(node.prefix());
        if (cache.size() > 4) cache.removeFirst();
        return candidates.get(chosen);
    }
}
