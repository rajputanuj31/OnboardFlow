import { NextResponse, type NextRequest } from "next/server";

// Every /api/* call reaches the API from this server, so the API would see one address for all
// visitors. This passes the visitor's address on, with a secret shared with the API so the API
// can tell it apart from an address anyone could claim.
export const SECRET_HEADER = "x-onboardflow-proxy-secret";
export const CLIENT_IP_HEADER = "x-onboardflow-client-ip";

// The visitor's address as reported by the hosting platform. On Vercel both headers are set by
// the platform, which overwrites anything the browser sent. Elsewhere, put a reverse proxy in
// front that does the same, or these headers can be forged.
export function visitorIp(headers: Headers): string | null {
  const real = headers.get("x-real-ip")?.trim();
  if (real) return real;
  return headers.get("x-forwarded-for")?.split(",")[0]?.trim() || null;
}

export function apiRequestHeaders(
  incoming: Headers,
  secret: string | undefined,
): Headers {
  const headers = new Headers(incoming);
  headers.delete(SECRET_HEADER); // never pass on values the browser sent
  headers.delete(CLIENT_IP_HEADER);
  const ip = visitorIp(incoming);
  if (secret && ip) {
    headers.set(SECRET_HEADER, secret);
    headers.set(CLIENT_IP_HEADER, ip);
  }
  return headers;
}

export function proxy(request: NextRequest) {
  return NextResponse.next({
    request: {
      headers: apiRequestHeaders(request.headers, process.env.API_PROXY_SECRET),
    },
  });
}

export const config = { matcher: "/api/:path*" };
