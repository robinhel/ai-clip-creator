import { type NextRequest, NextResponse } from "next/server";

import { isLocalHost, isSameOrigin } from "../localHost";

// API_BASE overrides NEXT_PUBLIC_API_BASE for server-side proxy calls in Docker Compose
// (web container reaches api container at http://api:8000, not localhost:8000)
const API_BASE =
  process.env.API_BASE ?? process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

/**
 * Adressen på API:t. Next har avkodat delarna en gång. De kodas igen, så att # och ? i ett filnamn inte kapar adressen.
 * Punktdelar kodas inte av encodeURIComponent och skulle leda till en annan väg: då blir svaret null.
 */
function apiUrl(path: string[]): URL | null {
  if (path.some((part) => part.split(/[/\\]/).some((p) => p === "." || p === ".."))) return null;
  return new URL(`${API_BASE}/${path.map(encodeURIComponent).join("/")}`);
}

async function proxy(req: NextRequest, path: string[]): Promise<NextResponse> {
  // The proxy talks to the API from 127.0.0.1, so the API cannot see who asked. Check the name here.
  if (!isLocalHost(req.headers.get("host"))) {
    return NextResponse.json({ detail: "Forbidden: open the dashboard on localhost." }, { status: 403 });
  }
  // Another web page open in the browser may not use the proxy. Origin is checked here and not sent on,
  // so the dashboard works on any port; the API's own Origin check is for calls straight to :8000.
  if (!isSameOrigin(req.headers.get("origin"), req.headers.get("host"))) {
    return NextResponse.json({ detail: "Forbidden: this origin may not use the dashboard." }, { status: 403 });
  }
  const url = apiUrl(path);
  if (!url) return NextResponse.json({ detail: "The address is not valid." }, { status: 400 });
  url.search = req.nextUrl.search;

  const headers: Record<string, string> = {};
  req.headers.forEach((value, key) => {
    // fetch sätter längden själv utifrån bodyn; en vidarebefordrad längd kan krocka med den.
    // Adress-headers skickas inte vidare: uvicorn litar på dem, och då kunde vem som helst se ut att anropa från datorn.
    // Expect (curl vid stora uppladdningar) vägras av Nodes fetch. Origin är redan kontrollerad ovan.
    if (!["host", "content-length", "expect", "x-forwarded-for", "x-real-ip", "forwarded", "x-forwarded-host", "origin"].includes(key.toLowerCase()))
      headers[key] = value;
  });
  const apiKey = process.env.API_KEY;
  if (apiKey) {
    headers["x-api-key"] = apiKey;
  }

  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  try {
    const upstream = await fetch(url.toString(), {
      method: req.method,
      headers,
      // Bytes, inte text: en PNG (overlay-bilden) måste komma fram oförändrad.
      body: hasBody ? await req.arrayBuffer() : undefined,
      cache: "no-store",
    });
    const contentType = upstream.headers.get("content-type") ?? "application/json";
    const responseHeaders: Record<string, string> = { "Content-Type": contentType };
    // Pass through range/streaming headers so video playback works, and the file name for downloads
    for (const h of ["Content-Range", "Accept-Ranges", "Content-Length", "Content-Disposition"]) {
      const v = upstream.headers.get(h);
      if (v) responseHeaders[h] = v;
    }
    // Stream body directly — avoids buffering large files and supports Range requests
    return new NextResponse(upstream.body, {
      status: upstream.status,
      headers: responseHeaders,
    });
  } catch (err) {
    console.error("[proxy] Backend unavailable:", url.toString(), (err as Error).message);
    return NextResponse.json({ detail: "Backend unavailable" }, { status: 503 });
  }
}

type Ctx = { params: Promise<{ path: string[] }> };

export async function GET(req: NextRequest, ctx: Ctx) {
  return proxy(req, (await ctx.params).path);
}
export async function POST(req: NextRequest, ctx: Ctx) {
  return proxy(req, (await ctx.params).path);
}
export async function PATCH(req: NextRequest, ctx: Ctx) {
  return proxy(req, (await ctx.params).path);
}
export async function PUT(req: NextRequest, ctx: Ctx) {
  return proxy(req, (await ctx.params).path);
}
export async function DELETE(req: NextRequest, ctx: Ctx) {
  return proxy(req, (await ctx.params).path);
}
