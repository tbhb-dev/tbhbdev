// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import {
  COLORS,
  label,
  SCALES,
  STEPS,
  swatchName,
  swatchStep,
  USES,
  variable,
} from "./palette.ts";

const swatch = (scale: string, step: number, alpha: boolean) =>
  `<button type="button" class="tbhb-swatch ${alpha ? "tbhb-swatch-alpha" : "tbhb-solid"}" data-scale="${scale}" data-step="${swatchStep(step, alpha)}" aria-label="${swatchName(scale, step, alpha)}" title="${variable(scale, step, alpha)}" style="--tbhb-swatch: var(${variable(scale, step, alpha)})"></button>`;

export default { title: "Tokens/Colors" };

export const Colors = {
  render: () => `<main class="tbhb-page tbhb-colors">
  <h1>Colors</h1>
  <p>${COLORS}</p>
  <fieldset class="tbhb-toggle">
    <legend>Scales</legend>
    <label><input type="radio" name="tbhb-variant" value="solid" checked> Solid</label>
    <label><input type="radio" name="tbhb-variant" value="alpha"> Alpha</label>
  </fieldset>
  <div class="tbhb-grid">
    <span></span>${USES.map((use) => `<span class="tbhb-use" style="grid-column: span ${String(use.steps)}">${use.name}</span>`).join("")}
    <span></span>${STEPS.map((step) => `<span class="tbhb-step">${String(step)}</span>`).join("")}
    ${SCALES.map(
      (scale) =>
        `<span class="tbhb-name">${label(scale)}</span>${STEPS.map((step) => `<div>${swatch(scale, step, false)}${swatch(scale, step, true)}</div>`).join("")}`,
    ).join("")}
  </div>
</main>`,
};
