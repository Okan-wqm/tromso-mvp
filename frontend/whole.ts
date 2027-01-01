// What a line never breaks in: a code (B-2026-001) and a figure with its unit (12.0 °C). A narrow column broke the one after a
// hyphen and the other at its space, and half a code or a figure without its unit is read wrong. One rule for every list, in both
// looks: the islands' cells and chips draw their words by it (ui/Whole.tsx), a list a template writes is gone over (cards.ts).
// Only the drawing: the server's words stay letter for letter as they are, for whoever searches or copies them, and for the
// tests that say a confidential figure is on no page.
const CODE = String.raw`(?<![\p{L}\d-])[\p{Lu}\d][\p{L}\d]{0,11}(?:-[\p{L}\d]{1,12}){1,3}(?![\p{L}\d-])`;
const UNIT = String.raw`(?:%|‰|°C|(?:µg|mg|g|kg|t|NOK|MJ|kWh?|m³|m²|mm|cm|m|ml|L)(?:\/(?:kg|L|m³|m²|t|h|d))?)`;
const VALUE = String.raw`\d[\d.,\u00a0\u202f]* ${UNIT}(?![\p{L}\d])`;
const WHOLE = new RegExp(`(${CODE}|${VALUE})`, 'gu');

/** A text in pieces: every second one (the odd ones) is whole. A word with a hyphen and no digit ("Ice-slurry") is no code. */
export function pieces(text: string): string[] {
  const found: string[] = [''];
  text.split(WHOLE).forEach((part, at) => {
    if (at % 2 && /\d/.test(part)) found.push(part, '');
    else found[found.length - 1] += part;
  });
  return found;
}

/** A chip that says a sentence has room for it: two or three lines, not a word on each (ds.css, [data-long]). */
export const isLong = (text: string): boolean => text.trim().length > 24;

/** The same in a table the server wrote. What is whole already is passed over, so it can be gone over again. */
export function keepWhole(table: HTMLTableElement): void {
  const doc = table.ownerDocument;
  const texts: Text[] = [];
  for (const body of table.tBodies) {
    const walker = doc.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    for (let text = walker.nextNode(); text; text = walker.nextNode()) texts.push(text as Text);
  }
  for (const text of texts) {
    if (text.parentElement?.closest('.ui-whole, [data-island], script, style, textarea, select, svg')) continue;
    const parts = pieces(text.data);
    if (parts.length === 1) continue;
    text.replaceWith(...parts.flatMap((part, at): (string | Node)[] => {
      if (!(at % 2)) return part ? [part] : [];
      const whole = doc.createElement('span');
      whole.className = 'ui-whole';
      whole.textContent = part;
      return [whole];
    }));
  }
  for (const chip of table.querySelectorAll('tbody :is(.ui-chip, .badge)')) {
    const seen = [...chip.childNodes].filter((node) => !(node instanceof Element && node.matches('svg, .sr-only')));
    chip.toggleAttribute('data-long', isLong(seen.map((node) => node.textContent ?? '').join('').replace(/\s+/g, ' ')));
  }
}
