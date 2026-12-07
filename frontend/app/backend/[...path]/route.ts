const reads = /^api\/v1\/(?:auth\/me|providers\/(?:available|configured)|config\/status|research(?:\/history|\/[0-9a-f-]{36}(?:\/(?:report|evidence|claims|events))?)?)$/;
const writes = {
  POST: /^api\/v1\/(?:auth\/(?:register|login|logout)|providers\/(?:connect\/(?:llm|search)|test)|research)$/,
  PATCH: /^api\/v1\/providers\/configuration$/,
  DELETE: /^api\/v1\/(?:auth\/me|providers\/(?:llm|search))$/,
};

async function boundedBody(request: Request) {
  if (!request.body) return undefined;
  const reader = request.body.getReader();
  const decoder = new TextDecoder();
  let total = 0;
  let content = "";
  for (;;) {
    const chunk = await reader.read();
    if (chunk.done) break;
    total += chunk.value.byteLength;
    if (total > 16384) {
      void reader.cancel();
      throw new RangeError("Request body is too large.");
    }
    content += decoder.decode(chunk.value, { stream: true });
  }
  return content + decoder.decode();
}

async function proxy(request: Request, ctx: RouteContext<"/backend/[...path]">) {
  const { path } = await ctx.params;
  const endpoint = path.join("/");
  const allowed = request.method === "GET" ? endpoint === "health" || reads.test(endpoint)
    : writes[request.method as keyof typeof writes]?.test(endpoint);
  if (!allowed) {
    return Response.json({ detail: "Unknown AMOR endpoint." }, { status: 404 });
  }
  try {
    const base = process.env.NEXT_PUBLIC_API_BASE_URL || "http://127.0.0.1:8000";
    const target = new URL(endpoint, base.replace(/\/+$/, "") + "/");
    target.search = new URL(request.url).search;
    const headers = new Headers();
    for (const name of ["accept", "content-type", "last-event-id", "x-csrf-token", "origin"]) {
      const value = request.headers.get(name);
      if (value) headers.set(name, value);
    }
    const cookie = request.headers.get("cookie")?.split(";").map((part) => part.trim())
      .find((part) => /^amor_session=[A-Za-z0-9_-]{43}$/.test(part));
    if (cookie) headers.set("Cookie", cookie);
    const upstream = await fetch(target, {
      method: request.method,
      headers,
      body: request.method === "GET" ? undefined : await boundedBody(request),
      cache: "no-store",
      redirect: "manual",
      signal: request.signal,
    });
    const result = new Headers({ "Cache-Control": "no-store, no-transform" });
    for (const name of ["content-type", "retry-after", "x-accel-buffering"]) {
      const value = upstream.headers.get(name);
      if (value) result.set(name, value);
    }
    for (const cookie of upstream.headers.getSetCookie()) result.append("Set-Cookie", cookie);
    return new Response(upstream.body, { status: upstream.status, headers: result });
  } catch (error) {
    if (error instanceof RangeError) return Response.json({ detail: "Request body is too large." }, { status: 413 });
    return Response.json({ detail: "AMOR backend is unreachable. Start the FastAPI server and try again." }, {
      status: 502,
    });
  }
}

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE };
