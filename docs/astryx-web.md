# Astryx web migration – phase 1

LoomStack's existing Next.js 15 / React 19 web application uses Astryx Core and the built Neutral theme (both pinned to 0.7.37). Legacy workflow screens inherit Option B's neutral colors and fabric-derived accent; migrated screens use native Astryx buttons and cards. This phase does not change mobile, backend auth, API contracts, tenant context, database or object storage.

## Fabric color

Published explicit hex values in the existing product snapshot/specifications take precedence; arbitrary shade names and shade numbers are not guessed. Catalogue tiles load a cover image lazily via the existing published product and image endpoints. Opening a fabric applies its stored hex or its dominant cover-image color. The image is sampled client-side via canvas, using a small 48×48 raster and a quantized dominant-pixel bin. Subsequent image selections replace the theme. A reset restores the default terracotta (#C2410C). The only persisted preference is the hex color in tab-scoped sessionStorage.

The true fabric color is never altered. The interactive accent is darkened if necessary for at least 4.5:1 contrast on white and off-white backgrounds. Status colors are not overridden. Fabric sampling requires the existing object store to permit anonymous CORS image reads from the website origin; if unavailable, the website uses the default theme and explains why. No new permissions or storage policies are introduced by this PR. Products with no image or explicit color are shown without invented swatches.

## Verification

Use Node 24: `npm ci`, `npm run lint`, `npm test`, `npm run build` from web/. Unit tests cover strict hex validation, accessible accents, published color precedence, and dominant pixel extraction. Test published photos and storage CORS on a real staging catalogue before production deployment. The remaining legacy forms and tables still need individual Astryx migration and functional regression testing.
