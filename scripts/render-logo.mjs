// Renders assets/logo.svg to the brand images Home Assistant (2026.3+) shows
// for this integration, and to assets/logo.png for the README.
//
//   npm install --no-save @resvg/resvg-js && node scripts/render-logo.mjs
import { Resvg } from "@resvg/resvg-js";
import { mkdir, readFile, writeFile } from "node:fs/promises";

const brand = "custom_components/southern_thermostat_timer/brand";
const svg = await readFile("assets/logo.svg");

async function render(out, width) {
  const png = new Resvg(svg, { fitTo: { mode: "width", value: width } })
    .render()
    .asPng();
  await writeFile(out, png);
  console.log(`${out} (${width} px)`);
}

await mkdir(brand, { recursive: true });
await render(`${brand}/icon.png`, 256);
await render(`${brand}/icon@2x.png`, 512);
await render("assets/logo.png", 128);
