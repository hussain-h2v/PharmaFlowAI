import { NextResponse, type NextRequest } from "next/server";

// The browser talks to one origin, so the session cookie stays first-party.
// Only /api is forwarded: the agents' /internal routes are not reachable from here.
export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  return NextResponse.rewrite(new URL(pathname + search, process.env.API_URL ?? "http://127.0.0.1:8000"));
}

export const config = { matcher: "/api/:path*" };
