// Renders assets/logo.svg to the brand images Home Assistant (2026.3+) shows
// for this integration and to assets/logo.png, and assets/header.svg to the
// README banner assets/header.png (at 2x).
//
//   npm install --no-save @resvg/resvg-js && node scripts/render-logo.mjs
import { Resvg } from "@resvg/resvg-js";
import { mkdir, readFile, writeFile } from "node:fs/promises";

const brand = "custom_components/southern_thermostat_timer/brand";
async function render(src, out, width) {
  const png = new Resvg(await readFile(src), {
    fitTo: { mode: "width", value: width },
    font: { loadSystemFonts: true },
  })
    .render()
    .asPng();
  await writeFile(out, png);
  console.log(`${out} (${width} px)`);
}

await mkdir(brand, { recursive: true });
await render("assets/logo.svg", `${brand}/icon.png`, 256);
await render("assets/logo.svg", `${brand}/icon@2x.png`, 512);
await render("assets/logo.svg", "assets/logo.png", 128);
await render("assets/header.svg", "assets/header.png", 2040);
