"""Verify AWS request and response contracts against botocore without network calls."""

import unittest
from datetime import UTC, datetime, timedelta

import boto3
from agentreconcile.live import Window
from agentreconcile.live_models import BedrockModel, Plan
from agentreconcile.telemetry import CloudWatchTelemetry
from botocore.stub import ANY, Stubber


def client(service):
    return boto3.client(
        service, region_name="us-east-1",
        aws_access_key_id="offline-contract-test", aws_secret_access_key="offline-contract-test",
    )


class BedrockContractTest(unittest.TestCase):
    def test_converse_returns_structured_plan_and_provider_usage(self):
        runtime = client("bedrock-runtime")
        model = "amazon.nova-lite-v1:0"
        with Stubber(runtime) as stub:
            stub.add_response("converse", {
                "output": {"message": {"role": "assistant", "content": [{"text": '{"tools":["traffic"]}'}]}},
                "stopReason": "end_turn",
                "usage": {"inputTokens": 90, "outputTokens": 8, "totalTokens": 98},
                "metrics": {"latencyMs": 300},
            }, {
                "modelId": model,
                "system": [{"text": ANY}],
                "messages": [{"role": "user", "content": [{"text": ANY}]}],
                "inferenceConfig": {"maxTokens": 700, "temperature": 0.0},
            })
            reply = BedrockModel(runtime, model).complete("plan", {"available_tools": ["traffic"]}, Plan, 10)
            self.assertEqual(Plan.model_validate(reply.output).tools, ["traffic"])
            self.assertEqual((reply.input_tokens, reply.output_tokens), (90, 8))
            stub.assert_no_pending_responses()


class CloudWatchContractTest(unittest.TestCase):
    def setUp(self):
        self.metrics = client("cloudwatch")
        self.logs = client("logs")
        self.ecs = client("ecs")
        self.elb = client("elbv2")
        self.target_group = "arn:aws:elasticloadbalancing:us-east-1:123456789012:targetgroup/portfolio/1000000000000000"
        self.collector = CloudWatchTelemetry(
            self.ecs, self.elb, self.metrics, self.logs, "cluster", "service", "app/portfolio/1000000000000000",
            self.target_group, "/ecs/portfolio",
        )
        end = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        self.window = Window(end - timedelta(minutes=15), end)

    def test_metrics_preserve_measured_zero_and_distinguish_missing_series(self):
        with Stubber(self.metrics) as stub:
            stub.add_response("get_metric_data", {"MetricDataResults": [
                {"Id": "metric0", "Timestamps": [self.window.start], "Values": [0.0], "StatusCode": "Complete"},
                {"Id": "metric1", "Timestamps": [], "Values": [], "StatusCode": "Complete"},
                {"Id": "metric2", "Timestamps": [], "Values": [], "StatusCode": "Complete"},
            ]}, {
                "StartTime": self.window.start, "EndTime": self.window.end,
                "MetricDataQueries": [{
                    "Id": f"metric{index}", "MetricStat": {"Metric": {
                        "Namespace": "AWS/ApplicationELB", "MetricName": name,
                        "Dimensions": [{"Name": "LoadBalancer", "Value": self.collector.alb}],
                    }, "Period": 60, "Stat": "Sum"}, "ReturnData": True,
                } for index, name in enumerate(["RequestCount", "HTTPCode_Target_5XX_Count", "HTTPCode_ELB_5XX_Count"])],
                "ScanBy": "TimestampAscending",
            })
            series = self.collector.read("traffic", self.window)["series"]
            self.assertEqual(series["RequestCount"], [[self.window.start.isoformat(), 0.0]])
            self.assertEqual(series["HTTPCode_Target_5XX_Count"], [])
            stub.assert_no_pending_responses()

    def test_health_queries_the_configured_service_and_target_group(self):
        with Stubber(self.ecs) as ecs_stub, Stubber(self.elb) as elb_stub:
            ecs_stub.add_response("describe_services", {"services": [{
                "desiredCount": 2, "runningCount": 1, "pendingCount": 1,
                "deployments": [{"taskDefinition": "agentreconcile:1", "status": "PRIMARY",
                                 "rolloutState": "IN_PROGRESS", "runningCount": 1, "pendingCount": 1}],
            }]}, {"cluster": "cluster", "services": ["service"]})
            elb_stub.add_response("describe_target_health", {"TargetHealthDescriptions": [
                {"Target": {"Id": "10.0.0.2", "Port": 3000}, "TargetHealth": {"State": "healthy"}},
                {"Target": {"Id": "10.0.0.3", "Port": 3000}, "TargetHealth": {"State": "initial"}},
            ]}, {"TargetGroupArn": self.target_group})
            result = self.collector.read("health", self.window)
            self.assertEqual((result["desired"], result["running"], result["pending"]), (2, 1, 1))
            self.assertEqual(result["target_states"], {"healthy": 1, "initial": 1})
            ecs_stub.assert_no_pending_responses()
            elb_stub.assert_no_pending_responses()

    def test_log_pagination_returns_aggregates_without_raw_messages(self):
        start = int(self.window.start.timestamp() * 1000)
        params = {"logGroupName": "/ecs/portfolio", "startTime": start,
                  "endTime": int(self.window.end.timestamp() * 1000), "limit": 1000}
        with Stubber(self.logs) as stub:
            stub.add_response("filter_log_events", {
                "events": [{"timestamp": start + 10, "message": "WARN opaque message"}], "nextToken": "page2",
            }, params)
            stub.add_response("filter_log_events", {
                "events": [{"timestamp": start + 20, "message": "INFO opaque message"}],
            }, {**params, "nextToken": "page2"})
            result = self.collector.read("logs", self.window)
            self.assertEqual(result["level_counts"], {"WARN": 1, "INFO": 1})
            self.assertFalse(result["truncated"])
            self.assertNotIn("opaque message", str(result))
            stub.assert_no_pending_responses()


if __name__ == "__main__":
    unittest.main()
