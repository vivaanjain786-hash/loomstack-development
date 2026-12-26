import { NextRequest, NextResponse } from "next/server";

async function proxy(request: NextRequest, path: string[]) {
  const baseUrl = process.env.LOOMSTACK_API_URL ?? "http://localhost:5000";
  const isPublicCatalogue = path[0] === "public" && path[1] === "catalogue";
  if (isPublicCatalogue) {
    const upstreamUrl = new URL(`/api/v1/${path.join("/")}`, baseUrl);
    upstreamUrl.search = request.nextUrl.search;
    const headers = new Headers();
    if (request.method !== "GET" && request.method !== "HEAD") {
      headers.set("Content-Type", "application/json");
    }
    const idempotencyKey = request.headers.get("Idempotency-Key");
    if (idempotencyKey) headers.set("Idempotency-Key", idempotencyKey);
    const upstream = await fetch(upstreamUrl, {
      method: request.method,
      headers,
      body: request.method !== "GET" && request.method !== "HEAD"
        ? await request.text()
        : undefined,
      cache: "no-store",
    });
    const contentType = upstream.headers.get("content-type") ?? "";
    if (contentType.includes("application/json")) {
      return NextResponse.json(await upstream.json(), { status: upstream.status });
    }
    return new NextResponse(await upstream.text(), { status: upstream.status });
  }
  const session = request.cookies.get("loomstack_session")?.value;
  const companyId = request.cookies.get("loomstack_company_id")?.value;
  const tenantId =
    request.cookies.get("loomstack_tenant_id")?.value ??
    process.env.LOOMSTACK_TENANT_ID;
  const customerAccountId = request.cookies.get("loomstack_customer_account_id")?.value;
  if (!session) {
    return NextResponse.json(
      { error: { code: "AUTHENTICATION_REQUIRED", message: "Please sign in." } },
      { status: 401 },
    );
  }
  if (!companyId) {
    return NextResponse.json(
      { error: { code: "COMPANY_REQUIRED", message: "Select a company workspace." } },
      { status: 400 },
    );
  }

  const upstreamUrl = new URL(`/api/v1/${path.join("/")}`, baseUrl);
  upstreamUrl.search = request.nextUrl.search;
  const headers = new Headers();
  headers.set("Authorization", `Bearer ${session}`);
  headers.set("X-Company-Id", companyId);
  if (tenantId) headers.set("X-Tenant-Id", tenantId);
  if (customerAccountId) headers.set("X-Customer-Account-Id", customerAccountId);
  if (request.method !== "GET" && request.method !== "HEAD") {
    headers.set("Content-Type", "application/json");
  }

  let body: string | undefined;
  if (request.method !== "GET" && request.method !== "HEAD") {
    body = await request.text();
  }

  const upstream = await fetch(upstreamUrl, {
    method: request.method,
    headers,
    body,
    cache: "no-store",
  });
  const contentType = upstream.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    return NextResponse.json(await upstream.json(), { status: upstream.status });
  }
  return new NextResponse(await upstream.text(), { status: upstream.status });
}

export function GET(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  return context.params.then((params) => proxy(request, params.path));
}

export function POST(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  return context.params.then((params) => proxy(request, params.path));
}

export function PUT(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  return context.params.then((params) => proxy(request, params.path));
}

export function DELETE(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  return context.params.then((params) => proxy(request, params.path));
}
