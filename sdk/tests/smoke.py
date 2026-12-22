"""Exercise the running engine, optional FastAPI reference service, and dashboard proxy."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request, urlopen
from uuid import uuid4

from agentreconcile import Client, EngineError, Observation, Step, Workflow


def post(base, path, body):
    request = Request(base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--agent")
    parser.add_argument("--dashboard")
    args = parser.parse_args()
    client = Client()
    repaired = client.incident()
    expected = repaired["result"]
    assert expected["status"] == "VERIFIED" and expected["correct"] and expected["fresh"], expected
    assert not client.incident(mode="UNVALIDATED", persist=False)["fresh"]
    assert client.replay(repaired["id"])["result"] == expected
    trace = list(client.trace(repaired["id"]))
    assert trace[0]["type"] == "run" and trace[-1]["result"] == expected

    def approve():
        return client.approve(repaired["id"], "smoke-approval")

    with ThreadPoolExecutor(4) as pool:
        receipts = list(pool.map(lambda _: approve(), range(4)))
    assert all(receipt == receipts[0] for receipt in receipts)
    try:
        client.approve(repaired["id"], str(uuid4()))
    except EngineError as error:
        assert error.status == 409
    else:
        raise AssertionError("Second action key was accepted")

    workflow = Workflow(
        resources=(Observation("resource", "initial"),),
        nodes=(Step("read", resource="resource", operation="READ"), Step("response", after=("read",), costMs=25)),
        output="response",
        changes=({"resource": "resource", "value": "updated", "atMs": 15, "deliveryMs": -1},),
    )
    assert client.run(workflow)["result"]["diagnosis"] == "updated"
    if args.agent:
        assert post(args.agent, "/investigate", {"scenario": "inventory"})["result"]["correct"]
    if args.dashboard:
        with urlopen(args.dashboard, timeout=10) as response:
            assert b"Incident investigation" in response.read()
        assert post(args.dashboard, "/api/incidents", {"scenario": "rollback"})["result"]["fresh"]
    print("Smoke checks passed: repair, replay, trace, concurrent idempotency, custom graph and configured frontends.")


if __name__ == "__main__":
    main()
