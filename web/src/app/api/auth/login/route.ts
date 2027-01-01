import { NextRequest, NextResponse } from "next/server";

export async function POST(request: NextRequest) {
  const baseUrl = process.env.LOOMSTACK_API_URL ?? "http://localhost:5000";
  const body = await request.text();
  const upstream = await fetch(`${baseUrl}/api/v1/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body,
    cache: "no-store",
  });
  const data = await upstream.json();
  if (!upstream.ok) {
    return NextResponse.json(data, { status: upstream.status });
  }

  const response = NextResponse.json(data);
  response.cookies.set("loomstack_session", data.session, {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge: 28800,
  });
  const company = data.companies?.[0];
  if (company?.company_id) {
    response.cookies.set("loomstack_company_id", String(company.company_id), { path: "/" });
  }
  if (company?.customer_account_id) {
    response.cookies.set(
      "loomstack_customer_account_id",
      String(company.customer_account_id),
      { path: "/" },
    );
  }
  const tenantId =
    company?.tenant_id ?? process.env.LOOMSTACK_TENANT_ID ?? "";
  if (tenantId) {
    response.cookies.set("loomstack_tenant_id", String(tenantId), { path: "/" });
  }
  return response;
}
