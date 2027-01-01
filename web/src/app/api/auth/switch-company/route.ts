import { NextRequest, NextResponse } from "next/server";

export async function POST(request: NextRequest) {
  const session = request.cookies.get("loomstack_session")?.value;
  if (!session) {
    return NextResponse.json(
      { error: { code: "AUTHENTICATION_REQUIRED", message: "Please sign in." } },
      { status: 401 },
    );
  }
  const payload = await request.json().catch(() => ({}));
  const companyId = String(payload?.company_id ?? "").trim();
  const tenantId = String(payload?.tenant_id ?? "").trim();
  if (!companyId) {
    return NextResponse.json(
      { error: { code: "VALIDATION_ERROR", message: "company_id is required." } },
      { status: 400 },
    );
  }
  const response = NextResponse.json({ company_id: companyId, tenant_id: tenantId || null });
  response.cookies.set("loomstack_company_id", companyId, { path: "/" });
  if (tenantId) {
    response.cookies.set("loomstack_tenant_id", tenantId, { path: "/" });
  }
  return response;
}
