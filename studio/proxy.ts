import { timingSafeEqual } from "node:crypto";
import { NextResponse, type NextRequest } from "next/server";

export function proxy(request: NextRequest) {
  if (process.env.STUDIO_MODE==="production" || process.env.STUDIO_AUTH_MODE==="sso") return NextResponse.next();
  const password = process.env.STUDIO_WEB_PASSWORD;
  if (!password) return NextResponse.next();
  const expected = Buffer.from(`Basic ${Buffer.from(`studio:${password}`).toString("base64")}`);
  const received = Buffer.from(request.headers.get("authorization") ?? "");
  if (received.length === expected.length && timingSafeEqual(received, expected)) return NextResponse.next();
  return new NextResponse("Studio sign-in required.", {status:401,headers:{"WWW-Authenticate":'Basic realm="Technical Content Studio"'}});
}

export const config = { matcher: ["/", "/api/studio/:path*"] };
