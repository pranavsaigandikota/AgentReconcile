from agentreconcile import Client, Observation, Step, Workflow

flow = Workflow(
    resources=(Observation("releases/checkout", "v14", policy="FRESH"),),
    nodes=(
        Step("read", resource="releases/checkout", operation="READ"),
        Step("report", after=("read",), prefix="checkout", costMs=45),
    ),
    output="report",
    changes=({"resource": "releases/checkout", "atMs": 15, "deliveryMs": -1, "value": "v13"},),
)
client = Client()
run = client.run(flow)
print(run["result"]["status"], run["result"]["diagnosis"])
for line in client.trace(run["id"]):
    if line["type"] == "event":
        print(line["event"])
