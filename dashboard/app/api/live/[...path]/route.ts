import {NextRequest} from "next/server";

async function forward(request: NextRequest, context: {params: Promise<{path: string[]}>}) {
  const path = (await context.params).path.join("/");
  if (!/^(settings|runs(?:\/[0-9a-f-]{36})?)$/.test(path)) {
    return Response.json({message: "Unknown live investigation route."}, {status: 404});
  }
  const token = process.env.AR_LIVE_TOKEN;
  const agent = process.env.AR_AGENT_URL;
  if (!token || !agent) return Response.json({message: "Live investigations are unavailable."}, {status: 503});
  const post = request.method === "POST";
  if (post && path !== "runs") return new Response(null, {status: 405});
  if (post && request.headers.get("origin") !== request.nextUrl.origin) {
    const origin = request.headers.get("origin");
    if (!origin || new URL(origin).host !== request.headers.get("host")) {
      return Response.json({message: "This action requires a same-origin browser request."}, {status: 403});
    }
  }
  try {
    const body = post ? await request.text() : undefined;
    if (body && body.length > 4000) return Response.json({message: "Investigation question is too long."}, {status: 413});
    const result = await fetch(`${agent}/live/${path}`, {
      method: request.method, body, signal: AbortSignal.timeout(140_000), cache: "no-store",
      headers: {Authorization: `Bearer ${token}`, "Content-Type": "application/json"}
    });
    if (!result.ok) {
      const error = await result.json().catch(() => ({}));
      return Response.json({message: typeof error.detail === "string" ? error.detail : "Investigation request rejected."},
        {status: result.status});
    }
    return new Response(result.body, {headers: {"Content-Type": "application/json", "Cache-Control": "no-store"}});
  } catch {
    return Response.json({message: "The live investigation service could not be reached."}, {status: 502});
  }
}

export const GET = forward;
export const POST = forward;
