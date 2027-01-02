// The gap under a form's field, in a real browser with the real sheets, in both looks, on a telephone and a desktop (FBK-6: in the
// new look Change password and New message had none, and a label right under another box is read as that box's). What a field
// stands in is read from the templates, every one of them: a template written tomorrow is measured too. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

import { BROWSERS, skipWithout } from './browsers.js';
import { each } from './shell.js';

const GAP = 12;                 // px: twice what stands between a label and its own box in the new look (6)
const TAG = /<(\/?)(form|div|section|fieldset|details|td|li|article|dl)\b([^>]*)>|registration\/(?:_field|_form)\.html/g;
const classOf = (attributes: string): string => (/class="([^"]*)"/.exec(attributes)?.[1] ?? '').replace(/\{%[^%]*%\}|\{\{[^}]*\}\}/g, '').trim();

/** What a field stands in right inside a form or a notice, over all templates: "form.narrow-form", "form." (no class), "div.notice …". */
function parents(): string[] {
  const found = new Set<string>();
  for (const name of readdirSync('templates', { recursive: true }) as string[]) {
    if (!name.endsWith('.html')) continue;
    const text = readFileSync(join('templates', name), 'utf8').replace(/\{% comment %\}[\s\S]*?\{% endcomment %\}|\{#.*?#\}/g, '');
    const open: [string, string][] = [];
    for (const match of text.matchAll(TAG)) {
      const parent = open.at(-1);
      const field = match[2] === undefined || (match[1] === '' && /^field\b/.test(classOf(match[3] ?? '')));
      if (field && parent && (parent[0] === 'form' || /\bnotice\b/.test(parent[1]))) found.add(parent.join('.'));
      if (match[2] === undefined) continue;
      if (match[1] === '') open.push([match[2], classOf(match[3] ?? '')]);
      else while (open.length && open.pop()?.[0] !== match[2]);
    }
  }
  return [...found].sort();
}

const field = (name: string): string => `<div class="field"><label for="${name}">Name</label><input type="text" id="${name}"><div class="help">Help</div></div>`;

test('a field that stands in a form or a notice itself keeps its distance from what follows, in both looks (FBK-6)', { skip: skipWithout(BROWSERS) }, async () => {
  const kinds = parents();
  for (const known of ['form.', 'form.narrow-form', 'form.record-form']) assert.ok(kinds.includes(known), `${known} is not among ${kinds.join(', ')}`);
  // .filters and .ui-form-grid lay their fields out side by side: measured where they stand one under another
  const content = kinds.map((kind, number) => {
    const [tag, name] = [kind.slice(0, kind.indexOf('.')), kind.slice(kind.indexOf('.') + 1)];
    return `<${tag} class="${name}" data-kind="${kind}">${field(`a${number}`)}${field(`b${number}`)}${tag === 'form' ? '<button type="submit" class="button">Save</button>' : ''}</${tag}>`;
  }).join('\n') + `<form class="round-scope" data-kind="a grid, then a field"><div class="form-grid">${field('g')}</div><fieldset class="field field-set"><legend>Show</legend><label class="check"><input type="checkbox"> pH</label></fieldset></form>
<form class="record-form" data-kind="what the form says first, then a field"><p class="help">The holidays of a year.</p>${field('h')}</form>
<form class="record-form" data-kind="a grid, then a group of fields"><div class="form-grid">${field('i')}</div><fieldset class="form-fieldset"><legend>Temperature</legend>${field('j')}</fieldset></form>
<form class="record-form" data-kind="a grid, then what is said of the next part"><div class="form-grid">${field('k')}</div><p class="panel-help">Choose the location to count.</p></form>
<form class="record-form" data-kind="a grid, then the boxes asked for"><div class="form-grid">${field('l')}</div><div class="form-grid">${field('m')}</div></form>`;
  await each(() => content, async (look, open) => {
    for (const width of [390, 1366]) {
      const page = await open(width);
      const close = await page.evaluate((least) => [...document.querySelectorAll<HTMLElement>('[data-kind]')].flatMap((parent) => {
        // a grid ends where its fields do: in the classic look their margin stands inside it
        const parts = [...parent.children].map((part) => {
          const { top, left, right, bottom } = part.getBoundingClientRect();
          return { top, left, right, bottom: part.matches('.form-grid') ? Math.max(...[...part.children].map((each) => each.getBoundingClientRect().bottom)) : bottom };
        });
        return parts.slice(1).flatMap((part, index) => {
          const before = parts[index] as (typeof parts)[number];
          const under = part.top >= before.bottom - 1 && part.left < before.right && part.right > before.left;
          return under && part.top - before.bottom < least ? [`${parent.dataset.kind}: ${Math.round(part.top - before.bottom)} px`] : [];
        });
      }), GAP);
      assert.deepEqual(close, [], `${look} at ${width} px`);
      await page.close();
    }
  });
});

// A list of rows in a form (ds.css): its choices keep a width they can be read at (a rule of more weight had taken it: a
// delivery's "Choose a feed" read "A feed"), and a row of many fields is a group of its own (ui/RowGrid.tsx `labelled`), each field
// under its name, nothing past the edge.
test('the choices of a row are wide enough to read, and a row of ten fields stays inside the page', { skip: skipWithout(BROWSERS) }, async () => {
  const names = ['Product', 'Lot number', 'Expiry date', 'Location', 'Quantity', 'Counted in', 'Unit cost', 'Currency', 'Prescription number', 'Ordered for'];
  const field = (name: string, at: number, labelled: boolean): string => `<div class="field">${labelled ? `<label for="f${at}">${name}</label>` : ''}${at % 3 ? `<input type="text" id="${labelled ? 'f' : 't'}${at}" aria-label="${name}">`
    : `<select id="${labelled ? 'f' : 't'}${at}" aria-label="${name}"><option>Choose a feed or a medicine</option></select>`}</div>`;
  const table = `<form class="record-form"><div class="ui-form-grid-rows"><div class="ui-table-wrap"><table class="ui-table grid-table">
<thead><tr>${names.map((name) => `<th scope="col">${name}</th>`).join('')}</tr></thead><tbody><tr>${names.map((name, at) => `<td>${field(name, at, false)}</td>`).join('')}</tr></tbody></table></div></div></form>`;
  const cards = `<form class="record-form"><div class="ui-form-rows"><div class="ui-form-cards"><fieldset class="ui-form-card"><legend>1</legend><div class="ui-form-grid">${names.map((name, at) => field(name, at, true)).join('')}</div></fieldset></div></div></form>`;
  await each(() => `<div id="table">${table}</div><div id="cards">${cards}</div>`, async (look, open) => {
    for (const width of [390, 1280, 1920]) {
      const page = await open(width);
      const seen = await page.evaluate(() => {
        const narrowest = (part: string): number => Math.min(...[...document.querySelectorAll(`${part} select`)].map((select) => select.getBoundingClientRect().width));
        const group = document.querySelector('#cards .ui-form-card') as HTMLElement;
        const edge = group.getBoundingClientRect().right;
        const under = [...group.querySelectorAll('label')].every((label) => label.getBoundingClientRect().height > 0
          && label.getBoundingClientRect().bottom <= (label.nextElementSibling as Element).getBoundingClientRect().top + 1);
        return { table: narrowest('#table'), cards: narrowest('#cards'), under,
          past: Math.max(...[...group.querySelectorAll('input, select')].map((box) => box.getBoundingClientRect().right - edge)) };
      });
      assert.ok(seen.table >= 136, `${look} at ${width} px: a choice of ${seen.table} px`);
      assert.ok(seen.cards >= 136, `${look} at ${width} px: a choice of ${seen.cards} px in a card`);
      assert.ok(seen.past <= 0, `${look} at ${width} px: ${seen.past} px past the edge`);
      assert.ok(seen.under, `${look} at ${width} px: each field under its name`);
      await page.close();
    }
  });
});
