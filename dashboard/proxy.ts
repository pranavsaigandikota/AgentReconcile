import {createHash, timingSafeEqual} from "node:crypto";
import {NextRequest, NextResponse} from "next/server";

function digest(value: string) {
  return createHash("sha256").update(value).digest();
}

export function proxy(request: NextRequest) {
  if (process.env.AR_PRODUCT_MODE !== "live") return NextResponse.next();
  const host = request.headers.get("host") ?? "";
  if (process.env.AR_ALLOW_LOCAL_UI === "true" && /^(localhost|127\.0\.0\.1)(:\d+)?$/.test(host)) {
    return NextResponse.next();
  }
  const password = process.env.AR_UI_PASSWORD;
  if (!password || password.length < 24) return new NextResponse("Dashboard authorization is unavailable.", {status: 503});
  const expected = "Basic " + Buffer.from("operator:" + password).toString("base64");
  const input = request.headers.get("authorization") ?? "";
  if (!timingSafeEqual(digest(input), digest(expected))) {
    return new NextResponse("Dashboard credentials required.", {status: 401,
      headers: {"WWW-Authenticate": 'Basic realm="AgentReconcile operations", charset="UTF-8"', "Cache-Control": "no-store"}});
  }
  return NextResponse.next();
}

export const config = {matcher: ["/((?!_next/static|_next/image|favicon.ico|healthz).*)"]};
