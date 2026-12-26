"use client";

import { AppShell } from "@/components/AppShell";
import { ApiTable } from "@/components/ApiTable";
import { CreateMasterForm } from "@/components/CreateMasterForm";
import { CatalogueAdminWorkflow } from "@/components/CatalogueAdminWorkflow";

export default function CataloguePage() {
  return (
    <AppShell title="Fabric catalogue">
      <CreateMasterForm kind="mill" />
      <CatalogueAdminWorkflow />
      <ApiTable
        endpoint="catalogue/designs"
        title="Canonical fabric designs"
        columns={[
          { key: "mill_name", label: "Mill" },
          { key: "design_number", label: "Design" },
          { key: "design_name", label: "Name" },
          { key: "quality_name", label: "Quality" },
          { key: "grade", label: "Grade" },
        ]}
      />
    </AppShell>
  );
}
