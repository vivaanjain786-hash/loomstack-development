"use client";

import { AppShell } from "@/components/AppShell";
import { OcrWorkflow } from "@/components/OcrWorkflow";

export default function OcrPage() {
  return <AppShell title="OCR and documents"><OcrWorkflow /></AppShell>;
}
