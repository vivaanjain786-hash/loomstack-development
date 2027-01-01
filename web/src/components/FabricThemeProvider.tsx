"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { Theme } from "@astryxdesign/core/theme";
import { neutralTheme } from "@astryxdesign/theme-neutral/built";
import { DEFAULT_FABRIC_COLOR, fabricPalette, normalizeHex } from "@/lib/fabric-theme";

const STORAGE_KEY = "loomstack.fabric-color";
const FabricThemeContext = createContext({
  color: DEFAULT_FABRIC_COLOR,
  setColor: (_color: string) => { void _color; },
  reset: () => {},
});

export function useFabricTheme() {
  return useContext(FabricThemeContext);
}

export function FabricThemeProvider({ children }: { children: React.ReactNode }) {
  const [color, setRawColor] = useState(DEFAULT_FABRIC_COLOR);
  const setColor = useCallback((value: string) => {
    const valid = normalizeHex(value);
    if (!valid) return;
    setRawColor(valid);
    try { sessionStorage.setItem(STORAGE_KEY, valid); } catch { /* storage may be disabled */ }
  }, []);

  useEffect(() => {
    try {
      const saved = normalizeHex(sessionStorage.getItem(STORAGE_KEY));
      if (saved) setRawColor(saved);
    } catch { /* default is safe */ }
  }, []);

  const reset = useCallback(() => setColor(DEFAULT_FABRIC_COLOR), [setColor]);
  useEffect(() => {
    const { swatch, accent, muted } = fabricPalette(color);
    const root = document.documentElement.style;
    root.setProperty("--loom-fabric", swatch);
    root.setProperty("--loom-accent", accent);
    root.setProperty("--loom-accent-muted", muted);
  }, [color]);

  const context = useMemo(() => ({ color, setColor, reset }), [color, setColor, reset]);
  return (
    <Theme theme={neutralTheme} mode="light">
      <FabricThemeContext.Provider value={context}>{children}</FabricThemeContext.Provider>
    </Theme>
  );
}
