"use client";

import { AppShell } from "@/components/AppShell";
import { SalesWorkflow } from "@/components/SalesWorkflow";

export default function SalesPage() {
  return (
    <AppShell title="Sales orders">
      <SalesWorkflow />
    </AppShell>
  );
}
