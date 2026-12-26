"use client";

import { AppShell } from "@/components/AppShell";
import { ApiTable } from "@/components/ApiTable";
import { CreateMasterForm } from "@/components/CreateMasterForm";

export default function CustomersPage() {
  return (
    <AppShell title="Customers">
      <CreateMasterForm kind="customer" />
      <ApiTable
        endpoint="customers"
        title="Customer accounts"
        columns={[
          { key: "display_name", label: "Customer" },
          { key: "legal_name", label: "Legal name" },
          { key: "gstin", label: "GSTIN" },
          { key: "credit_days", label: "Credit days" },
          { key: "account_status", label: "Status" },
        ]}
      />
    </AppShell>
  );
}
