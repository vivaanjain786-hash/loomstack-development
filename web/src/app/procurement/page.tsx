"use client";

import { AppShell } from "@/components/AppShell";
import { ApiTable } from "@/components/ApiTable";
import { ProcurementWorkflow } from "@/components/ProcurementWorkflow";

export default function ProcurementPage() {
  return (
    <AppShell title="Procurement">
      <ProcurementWorkflow />
      <ApiTable
        endpoint="procurement/orders"
        title="Mill purchase orders"
        columns={[
          { key: "po_number", label: "PO number" },
          { key: "mill_name", label: "Mill" },
          { key: "supplier_name", label: "Supplier" },
          { key: "status", label: "Status" },
          { key: "created_at", label: "Created" },
        ]}
      />
    </AppShell>
  );
}
