import { NextRequest } from "next/server";

const engine = process.env.AR_ENGINE_URL ?? "http://127.0.0.1:8080";
const agent = process.env.AR_AGENT_URL;
const token = process.env.AR_TOKEN ?? "agentreconcile-local-demo";
const run = /^runs\/[0-9a-f-]{36}(?:\/(?:trace|replay|approve|deployment-change))?$/;

async function forward(request: NextRequest, context: {params: Promise<{path: string[]}>}) {
  if (process.env.AR_PRODUCT_MODE === "live") {
    return Response.json({message: "This instance serves live investigations."}, {status: 404});
  }
  const path = (await context.params).path.join("/");
  if (!["incidents", "runs", "evaluate"].includes(path) && !run.test(path)) {
    return Response.json({message: "Unknown endpoint"}, {status: 404});
  }
  const post = request.method === "POST";
  const origin = request.headers.get("origin");
  if (post && origin && new URL(origin).host !== request.headers.get("host")) {
    return Response.json({message: "Cross-origin writes are disabled"}, {status: 403});
  }
  const headers = new Headers({Authorization: `Bearer ${token}`});
  const key = request.headers.get("Idempotency-Key");
  if (key) headers.set("Idempotency-Key", key);
  let body: string | undefined;
  let url = `${engine}/v1/${path}`;
  try {
    if (post) {
      body = await request.text();
      if (body.length > 256_000) return Response.json({message: "Request too large"}, {status: 413});
      headers.set("Content-Type", "application/json");
    }
    if (agent && post && path === "incidents") {
      const {deadlineMs, changeAtMs, ...rest} = JSON.parse(body ?? "{}");
      body = JSON.stringify({...rest, deadline_ms: deadlineMs, change_at_ms: changeAtMs});
      url = `${agent}/investigate`;
    }
    const upstream = await fetch(url, {method: request.method, body, headers, cache: "no-store",
      signal: AbortSignal.timeout(20_000)});
    if (!upstream.ok) {
      return Response.json({message: upstream.status === 409 ? "The evidence changed or the action was already recorded."
        : `The engine rejected this request (HTTP ${upstream.status}).`}, {status: upstream.status});
    }
    return new Response(upstream.body, {status: upstream.status, headers: {
      "Content-Type": upstream.headers.get("content-type") ?? "application/json",
      "Cache-Control": "no-store"
    }});
  } catch {
    return Response.json({message: "Could not reach the investigation service. Check that the local stack is running."}, {status: 502});
  }
}

export const GET = forward;
export const POST = forward;
