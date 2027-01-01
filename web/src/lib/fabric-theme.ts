export const DEFAULT_FABRIC_COLOR = "#C2410C";

export function normalizeHex(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const match = /^#?([0-9a-f]{6})$/i.exec(value.trim());
  return match ? "#" + match[1].toUpperCase() : null;
}

type RGB = [number, number, number];

function rgb(hex: string): RGB {
  return [1, 3, 5].map((offset) => parseInt(hex.slice(offset, offset + 2), 16)) as RGB;
}

function hex(values: RGB): string {
  return "#" + values.map((value) => Math.round(value).toString(16).padStart(2, "0")).join("").toUpperCase();
}

function luminance(color: string): number {
  const [r, g, b] = rgb(color).map((value) => {
    const srgb = value / 255;
    return srgb <= .04045 ? srgb / 12.92 : ((srgb + .055) / 1.055) ** 2.4;
  });
  return .2126 * r + .7152 * g + .0722 * b;
}

export function contrast(a: string, b: string): number {
  const [dark, light] = [luminance(a), luminance(b)].sort((x, y) => x - y);
  return (light + .05) / (dark + .05);
}

/** Keep the true swatch separate from the accessible interactive accent. */
export function fabricPalette(value: unknown) {
  const swatch = normalizeHex(value) ?? DEFAULT_FABRIC_COLOR;
  const channels = rgb(swatch);
  let accent = swatch;
  for (let step = 1; contrast(accent, "#FAFAFA") < 4.5 && step <= 100; step++) {
    accent = hex(channels.map(channel => channel * (1 - step / 100)) as RGB);
  }
  const muted = hex(channels.map(channel => channel * .12 + 255 * .88) as RGB);
  return { swatch, accent, muted };
}

/** Read only exact, explicitly published hex values; shade numbers are not colors. */
export function publishedSwatch(product: Record<string, unknown>): string | null {
  const snapshot = product.snapshot as Record<string, unknown> | undefined;
  const specs = product.specifications as Record<string, unknown> | undefined;
  for (const record of [snapshot, specs]) {
    if (!record || typeof record !== "object") continue;
    for (const [key, value] of Object.entries(record)) {
      if (/^(color|colour|shade)[ _-]?hex$/i.test(key) || /^(color|colour)$/i.test(key)) {
        if (typeof value === "string" && /^#?[a-f0-9]{6}$/i.test(value.trim())) return normalizeHex(value);
      }
    }
  }
  const name = snapshot?.shade_name;
  return typeof name === "string" && name.startsWith("#") ? normalizeHex(name) : null;
}

/** Quantize sampled pixels, then average the dominant bin. Ignore transparent pixels. */
export function dominantFabricColor(pixels: Uint8ClampedArray): string | null {
  const bins = new Map<string, { count: number; sum: RGB }>();
  for (let i = 0; i + 3 < pixels.length; i += 4) {
    if (pixels[i + 3] < 200) continue;
    const color: RGB = [pixels[i], pixels[i + 1], pixels[i + 2]];
    const key = color.map(channel => channel >> 5).join(",");
    const bin = bins.get(key) ?? { count: 0, sum: [0, 0, 0] };
    bin.count++;
    color.forEach((channel, j) => { bin.sum[j] += channel; });
    bins.set(key, bin);
  }
  const dominant = [...bins.values()].sort((a, b) => b.count - a.count)[0];
  return dominant ? hex(dominant.sum.map(channel => channel / dominant.count) as RGB) : null;
}
