"use client";

import { Button } from "@astryxdesign/core/Button";
import { useFabricTheme } from "./FabricThemeProvider";

export function FabricThemeControl() {
  const { color, reset } = useFabricTheme();
  return (
    <div className="fabric-theme-control" aria-label="Website fabric theme">
      <span className="theme-chip" style={{ backgroundColor: color }} aria-hidden="true" />
      <span className="theme-code" aria-live="polite">{color}</span>
      <Button label="Reset theme" variant="secondary" size="md" onClick={reset} />
    </div>
  );
}
