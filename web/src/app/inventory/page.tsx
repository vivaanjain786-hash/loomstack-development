"use client";

import { AppShell } from "@/components/AppShell";
import { ApiTable } from "@/components/ApiTable";
import { InventoryWorkflow } from "@/components/InventoryWorkflow";

export default function InventoryPage() {
  return (
    <AppShell title="Inventory">
      <InventoryWorkflow />
      <ApiTable
        endpoint="inventory/availability"
        title="Stock availability"
        columns={[
          { key: "design_number", label: "Design" },
          { key: "shade_name", label: "Shade" },
          { key: "location_name", label: "Location" },
          { key: "unit_type", label: "Unit" },
          { key: "on_hand_units", label: "On hand" },
          { key: "available_units", label: "Available" },
          { key: "reserved_units", label: "Reserved" },
          { key: "available_metres", label: "Available metres" },
        ]}
      />
      <ApiTable endpoint="inventory/movements" title="Stock movement ledger" columns={[
        { key: "occurred_at", label: "Time" },
        { key: "design_number", label: "Design" },
        { key: "movement_type", label: "Movement" },
        { key: "quantity_metres", label: "Metres" },
        { key: "source_type", label: "Source" },
        { key: "reason", label: "Reason" },
      ]} />
    </AppShell>
  );
}
