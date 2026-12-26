"use client";

import { AppShell } from "@/components/AppShell";
import { BillingWorkflow } from "@/components/BillingWorkflow";

export default function BillingPage() {
  return (
    <AppShell title="Billing">
      <BillingWorkflow />
    </AppShell>
  );
}
