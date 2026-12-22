"""Allowlisted live telemetry adapters. Model text never becomes a query or URL."""

from collections import Counter
from datetime import datetime, timezone
import json
import re
from urllib.error import HTTPError
from urllib.request import urlopen


class ActuatorTelemetry:
    max_age_seconds = {"runtime": 30}
    tools = {
        "health": "Current Spring Boot health endpoint status.",
        "traffic": "Cumulative application HTTP responses since process start, excluding Actuator and inference relay calls.",
        "runtime": "Committed JVM heap and peak thread count.",
    }

    def __init__(self, base_url):
        self.base_url = base_url.rstrip("/")
        self.target = "AgentReconcile engine"

    def read(self, tool, window):
        if tool == "health":
            try:
                with urlopen(self.base_url + "/actuator/health", timeout=5) as response:
                    return {"status": json.load(response)["status"], "source": "Spring Boot Actuator"}
            except HTTPError as error:
                with error:
                    if error.code == 503:
                        return {"status": json.load(error)["status"], "source": "Spring Boot Actuator"}
                    raise
        with urlopen(self.base_url + "/actuator/prometheus", timeout=5) as response:
            lines = response.read(2_000_001).decode().splitlines()
        if tool == "traffic":
            counts = Counter()
            for line in lines:
                if (line.startswith("http_server_requests_seconds_count{") and 'uri="/actuator/' not in line
                        and 'uri="/v1/chat/completions"' not in line):
                    status = re.search(r'\bstatus="([1-5][0-9]{2})"', line)
                    if status:
                        counts[status.group(1)] += int(float(line.split()[-1]))
            return {"source": "Micrometer", "scope": "since engine start; excludes Actuator and model relay",
                    "response_counts": dict(counts),
                    "measured_requests": sum(counts.values())}
        if tool == "runtime":
            heap = [float(line.split()[-1]) for line in lines
                    if line.startswith("jvm_memory_committed_bytes{") and 'area="heap"' in line]
            peak = [float(line.split()[-1]) for line in lines if line.startswith("jvm_threads_peak_threads ")]
            return {"source": "Micrometer", "committed_heap_bytes": int(sum(heap)) if heap else None,
                    "peak_threads": int(peak[0]) if peak else None}
        raise ValueError("Unknown tool")


class CloudWatchTelemetry:
    max_age_seconds = {}
    tools = {
        "health": "Current ECS service deployment and target health.",
        "traffic": "CloudWatch ALB request and HTTP 5xx counts, with period timestamps.",
        "runtime": "CloudWatch ECS CPU and memory percent, with period timestamps.",
        "logs": "CloudWatch log level counts for the same time range. Raw messages stay in CloudWatch.",
    }

    def __init__(self, ecs, elbv2, cloudwatch, logs, cluster, service, alb, target_group, log_group):
        self.ecs, self.elbv2, self.cloudwatch, self.logs = ecs, elbv2, cloudwatch, logs
        self.cluster, self.service, self.alb, self.target_group = cluster, service, alb, target_group
        self.log_group = log_group
        self.target = f"ECS {cluster}/{service}"

    def read(self, tool, window):
        if tool == "health":
            return self.health()
        if tool == "traffic":
            return self.metrics("AWS/ApplicationELB", {"LoadBalancer": self.alb},
                                ["RequestCount", "HTTPCode_Target_5XX_Count", "HTTPCode_ELB_5XX_Count"], "Sum", window)
        if tool == "runtime":
            return self.metrics("AWS/ECS", {"ClusterName": self.cluster, "ServiceName": self.service},
                                ["CPUUtilization", "MemoryUtilization"], "Average", window)
        if tool == "logs":
            return self.log_counts(window)
        raise ValueError("Unknown tool")

    def health(self):
        response = self.ecs.describe_services(cluster=self.cluster, services=[self.service])
        if len(response["services"]) != 1 or response.get("failures"):
            raise ValueError("Configured ECS service could not be read")
        service = response["services"][0]
        targets = self.elbv2.describe_target_health(TargetGroupArn=self.target_group)
        health = Counter(item["TargetHealth"]["State"] for item in targets["TargetHealthDescriptions"])
        deployments = sorted(({
            "task_definition": item["taskDefinition"], "rollout": item.get("rolloutState"),
            "status": item["status"], "running": item["runningCount"], "pending": item["pendingCount"],
        } for item in service["deployments"]), key=lambda item: (item["task_definition"], item["status"]))
        return {"source": "ECS and ELBv2", "desired": service["desiredCount"], "running": service["runningCount"],
                "pending": service["pendingCount"], "target_states": dict(health), "deployments": deployments}

    def metrics(self, namespace, dimensions, names, stat, window):
        queries = [{
            "Id": f"metric{index}", "MetricStat": {
                "Metric": {"Namespace": namespace, "MetricName": name,
                           "Dimensions": [{"Name": key, "Value": value} for key, value in dimensions.items()]},
                "Period": 60, "Stat": stat,
            }, "ReturnData": True,
        } for index, name in enumerate(names)]
        response = self.cloudwatch.get_metric_data(
            StartTime=window.start, EndTime=window.end, MetricDataQueries=queries, ScanBy="TimestampAscending",
        )
        if response.get("NextToken"):
            raise ValueError("CloudWatch response was incomplete")
        by_id = {result["Id"]: result for result in response["MetricDataResults"]}
        results = {}
        for index, name in enumerate(names):
            result = by_id[f"metric{index}"]
            if result["StatusCode"] != "Complete":
                raise ValueError("A CloudWatch metric was incomplete")
            results[name] = [[stamp.isoformat(), round(value, 6)] for stamp, value in
                             zip(result["Timestamps"], result["Values"], strict=True)]
        return {"source": "CloudWatch " + namespace, "statistic": stat, "period_seconds": 60,
                "window_ended_at": window.end.isoformat(), "series": results}

    def log_counts(self, window):
        params = {"logGroupName": self.log_group, "startTime": int(window.start.timestamp() * 1000),
                  "endTime": int(window.end.timestamp() * 1000), "limit": 1000}
        counts = Counter()
        latest = None
        for _ in range(4):
            response = self.logs.filter_log_events(**params)
            for event in response.get("events", []):
                matched = re.search(r"\b(ERROR|WARN(?:ING)?|INFO|DEBUG|FATAL)\b", event["message"], re.I)
                counts[matched.group(1).upper() if matched else "UNCLASSIFIED"] += 1
                latest = max(latest or event["timestamp"], event["timestamp"])
            if not response.get("nextToken"):
                break
            params["nextToken"] = response["nextToken"]
        return {"source": "CloudWatch Logs", "level_counts": dict(counts),
                "latest_at": datetime.fromtimestamp(latest / 1000, timezone.utc).isoformat() if latest else None,
                "truncated": bool(response.get("nextToken"))}
