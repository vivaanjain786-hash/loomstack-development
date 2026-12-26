"use client";

import { AppShell } from "@/components/AppShell";
import { ApiTable } from "@/components/ApiTable";
import { CreateMasterForm } from "@/components/CreateMasterForm";

export default function SuppliersPage() {
  return (
    <AppShell title="Suppliers">
      <CreateMasterForm kind="supplier" />
      <ApiTable
        endpoint="suppliers"
        title="Supplier master"
        columns={[
          { key: "supplier_name", label: "Supplier" },
          { key: "supplier_type", label: "Type" },
          { key: "primary_phone", label: "Phone" },
          { key: "email", label: "Email" },
          { key: "gstin", label: "GSTIN" },
          { key: "credit_days", label: "Credit days" },
        ]}
      />
    </AppShell>
  );
}
