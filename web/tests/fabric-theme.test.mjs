import assert from "node:assert/strict";
import { test } from "node:test";
import { DEFAULT_FABRIC_COLOR, contrast, dominantFabricColor, fabricPalette, normalizeHex, publishedSwatch } from "../src/lib/fabric-theme.ts";

test("validates strict six-digit hex and never uses CSS injection strings", () => {
  assert.equal(normalizeHex(" #aAbBcC "), "#AABBCC");
  assert.equal(normalizeHex("red; background: url(evil)"), null);
  assert.equal(normalizeHex("#fff"), null);
  assert.equal(fabricPalette("bogus").swatch, DEFAULT_FABRIC_COLOR);
  assert.equal(fabricPalette(DEFAULT_FABRIC_COLOR).accent, DEFAULT_FABRIC_COLOR);
});

test("preserves fabric swatch while producing accessible white CTAs and accent text", () => {
  for (const swatch of ["#FFFFFF", "#FFFF00", "#F8F7F4", "#B8860B", "#111827", "#C2410C", "#568DFF", "#EE77BB"]) {
    const palette = fabricPalette(swatch);
    assert.equal(palette.swatch, swatch);
    assert.ok(contrast(palette.accent, "#FFFFFF") >= 4.5, swatch);
    assert.ok(contrast(palette.accent, "#FAFAFA") >= 4.5, swatch);
  }
});

test("uses published hex, not an arbitrary shade number/name", () => {
  assert.equal(publishedSwatch({snapshot:{ shade_number:"123456", shade_name:"Royal blue" }}), null);
  assert.equal(publishedSwatch({specifications:{"Colour hex":"#556b2f"}}), "#556B2F");
  assert.equal(publishedSwatch({snapshot:{shade_name:"#C2410C"}}), "#C2410C");
});

test("dominant image sampling ignores transparent pixels and finds the largest color bin", () => {
  const pixels = new Uint8ClampedArray([193,65,12,255,194,66,13,255,192,64,11,255,255,255,255,255,0,0,0,0]);
  assert.equal(dominantFabricColor(pixels), "#C1410C");
  assert.equal(dominantFabricColor(new Uint8ClampedArray([0,0,0,0])), null);
});
