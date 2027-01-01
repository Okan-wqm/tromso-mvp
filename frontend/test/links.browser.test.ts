// A record's links in a real browser (core.links.LinkList: the systems a piece of equipment serves), in both looks: the
// classic form's markup (templates/core/widgets/link_list.html) and the record form island. It holds (FPG-10): a link of
// another department is not offered and not sent, and it keeps what was ticked, marked and typed in it, so choosing the
// other department and the first one again changes nothing of what is saved: not by itself, not when the form is drawn
// again meanwhile (another type of equipment), not when the save is refused in between. One link of those offered is the
// primary one. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { islandPage, serve, TEXTS } from './island-page.js';
import { linksOf, mirrors } from './sheets.js';

const SYSTEMS = [{ pk: '7', label: 'RAS-1', group: '1' }, { pk: '8', label: 'RAS-2', group: '1' }, { pk: '9', label: 'Hatchery', group: '2' }];
const STORED = new URLSearchParams([['department', '1'], ['type', 'pump'], ['systems', '7'], ['systems-primary', '7'], ['systems-7-role', 'Filtration'], ['systems-8-role', ''], ['systems-9-role', '']]);
const CHOICES = { department: [['1', 'Grow-out'], ['2', 'Hatchery']], type: [['pump', 'Pump'], ['blower', 'Blower']] } as const;
const ROW = ['data-links{% if widget.depends_on %} data-depends-on="{{ widget.depends_on }}"', '<div class="link-row" data-link{% if widget.depends_on %} data-group="{{ row.group }}"{% endif %}>',
  '<label class="check link-name"><input type="checkbox" name="{{ widget.name }}" value="{{ row.pk }}"', '<label class="check link-primary"><input type="radio" name="{{ widget.name }}-primary" value="{{ row.pk }}"',
  '<p class="link-none" data-none'];

function classic(sent: URLSearchParams): string {
  const select = (name: 'department' | 'type') => `<p class="field"><label for="${name}">${name}</label><select id="${name}" name="${name}"${name === 'type' ? ' data-refresh="_draft"' : ''}>${
    CHOICES[name].map(([value, label]) => `<option value="${value}"${sent.get(name) === value ? ' selected' : ''}>${label}</option>`).join('')}</select></p>`;
  const rows = SYSTEMS.map(({ pk, label, group }) => `<div class="link-row" data-link data-group="${group}">
    <label class="check link-name"><input type="checkbox" name="systems" value="${pk}"${sent.getAll('systems').includes(pk) ? ' checked' : ''}> ${label}</label>
    <label class="check link-primary"><input type="radio" name="systems-primary" value="${pk}"${sent.get('systems-primary') === pk ? ' checked' : ''}><span class="sr-only">${label} is the primary one</span></label>
    <label class="link-detail"><span class="sr-only">Role</span><input name="systems-${pk}-role" value="${sent.get(`systems-${pk}-role`) ?? ''}"></label></div>`).join('');
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Equipment</title>${linksOf('app_base.html')}</head><body><main class="content" id="content">
<form method="post" action="/save" novalidate><input type="hidden" name="look" value="classic">${select('department')}${select('type')}
<fieldset class="field field-set"><legend>Systems</legend><div class="links" data-links data-depends-on="department">${rows}<p class="link-none" data-none hidden>No system.</p></div></fieldset>
<div class="form-actions"><button type="submit" id="save">Save</button></div></form></main>
<dialog id="modal" ${Object.entries(TEXTS).map(([key, text]) => `data-${key}="${text}"`).join(' ')}><div data-modal-content></div></dialog>
<script type="module" src="/js/components.js"></script></body></html>`;
}

function next(sent: URLSearchParams): string {
  const field = (name: string, label: string, widget: Record<string, unknown>) => ({ name, label, help: null, required: false, disabled: false,
    fieldset: false, errors: [], initial: null, widget: { name, value: '', attrs: {}, ...widget } });
  const select = (name: 'department' | 'type') => field(name, name, { kind: 'select', attrs: name === 'type' ? { 'data-refresh': '_draft' } : {},
    groups: [{ label: null, options: CHOICES[name].map(([value, label]) => ({ value, label, selected: sent.get(name) === value, attrs: {} })) }] });
  return islandPage('recordform', {
    form: { action: '/save', multipart: false, errors: [], hidden: [{ name: 'look', value: 'next', kind: 'hidden' }], tabs: [{ key: 'general', label: 'General', help: null,
      hasErrors: false, fieldsets: [{ label: '', help: null, fields: [select('department'), select('type'), field('systems', 'Systems', { kind: 'links', dependsOn: 'department', primary: true,
        primaryLabel: 'Primary', primaryWords: '%(record)s is the primary one', columns: ['Role'], emptyText: 'No system.', rows: SYSTEMS.map(({ pk, label, group }) => ({
          pk, label, group, checked: sent.getAll('systems').includes(pk), primary: sent.get('systems-primary') === pk,
          details: [field(`systems-${pk}-role`, 'Role', { kind: 'text', value: sent.get(`systems-${pk}-role`) ?? '' })] })) })] }] }] },
    csrfToken: 'test-token', submit: 'Save', cancel: { href: '/equipment/', label: 'Cancel' }, optional: 'optional', tabsLabel: 'Sections', hasErrors: '(has errors)', delete: null, history: null,
  }, 'industry', 'en', 'Equipment');
}

const draw = (sent: URLSearchParams, look = sent.get('look')): string => (look === 'next' ? next(sent) : classic(sent));

test('a record\'s links keep what is ticked while another department is chosen', { skip: skipWithout(BROWSERS) }, async (t) => {
  assert.deepEqual(mirrors('core/widgets/link_list.html', ...ROW), [], 'the classic row is the template\'s');
  const posts: string[] = [];
  const server = await serve((look) => draw(STORED, look), posts, (body) => draw(body));
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  /** What a save would send of the links. */
  const sending = (tab: Page) => tab.evaluate(() => [...new FormData(document.querySelector('form[action="/save"]') as HTMLFormElement).entries()]
    .filter(([name]) => name.startsWith('systems')).map(([name, value]) => `${name}=${String(value)}`).sort());
  const row = (tab: Page, pk: string) => tab.locator('.link-row', { has: tab.locator(`[name="systems"][value="${pk}"]`) });
  const FULL = ['systems-7-role=Filtration', 'systems-8-role=Standby', 'systems-primary=8', 'systems=7', 'systems=8'];
  const OTHER = ['systems-9-role=Supply', 'systems-primary=9', 'systems=9'];
  const edited = async (tab: Page) => {             // a second system, its role, and it is the primary one now
    await row(tab, '8').locator('input[type="checkbox"]').check();
    await row(tab, '8').locator('[name="systems-8-role"]').fill('Standby');
    await row(tab, '8').locator('input[type="radio"]').check();
    assert.deepEqual(await sending(tab), FULL);
    await tab.selectOption('[name="department"]', '2');
    assert.equal(await row(tab, '7').isVisible(), false);
    assert.deepEqual(await sending(tab), ['systems-9-role='], 'another department\'s links are not sent');
    await row(tab, '9').locator('input[type="checkbox"]').check();
    await row(tab, '9').locator('[name="systems-9-role"]').fill('Supply');
    assert.deepEqual(await sending(tab), OTHER, 'the only link is the primary one');
  };
  try {
    for (const look of ['classic', 'next']) {
      const check = (name: string, body: (tab: Page) => Promise<void>) => t.test(`${look}: ${name}`, async () => {
        posts.length = 0;
        const tab = await browser.newPage({ viewport: { width: 1280, height: 900 } });
        try {
          await tab.goto(`${origin}/page/${look}/en`);
          await tab.waitForSelector('.link-row input[type="checkbox"]');
          await body(tab);
        } finally {
          await tab.close();
        }
      });
      const save = async (tab: Page) => {
        await tab.click('button[type="submit"]:has-text("Save")');
        await tab.waitForSelector('#posted', { timeout: 5000 });
        return [...new URLSearchParams(posts.at(-1)).entries()].filter(([name]) => name.startsWith('systems')).map(([name, value]) => `${name}=${value}`).sort();
      };
      await check('there and back, saved', async (tab) => {
        await edited(tab);
        await tab.selectOption('[name="department"]', '1');
        assert.deepEqual(await sending(tab), FULL);
        await tab.selectOption('[name="department"]', '2');
        assert.deepEqual(await sending(tab), OTHER);
        await tab.selectOption('[name="department"]', '1');
        assert.deepEqual(await save(tab), FULL);
      });
      await check('a stored link taken away stays away', async (tab) => {
        await row(tab, '7').locator('input[type="checkbox"]').uncheck();
        await tab.selectOption('[name="department"]', '2');
        await tab.selectOption('[name="department"]', '1');
        assert.deepEqual(await sending(tab), ['systems-7-role=Filtration', 'systems-8-role=']);
      });
      await check('the form drawn again for another type meanwhile', async (tab) => {
        await edited(tab);
        await tab.selectOption('[name="type"]', 'blower');
        await tab.waitForFunction(() => document.querySelector('form[action="/save"]')?.hasAttribute('data-drafting'));
        await tab.waitForFunction(() => !document.querySelector('form[action="/save"]')?.hasAttribute('data-drafting'), undefined, { timeout: 8000 });
        assert.deepEqual(await sending(tab), OTHER);
        await tab.selectOption('[name="department"]', '1');
        assert.deepEqual(await sending(tab), FULL);
      });
      await check('a save refused meanwhile', async (tab) => {
        await edited(tab);
        await tab.evaluate(() => {
          const form = document.querySelector('form[action="/save"]') as HTMLFormElement;
          form.append(Object.assign(document.createElement('input'), { type: 'hidden', name: '_refused', value: '1' }));
          form.dataset.before = '';
        });
        await tab.click('button[type="submit"]:has-text("Save")');
        await tab.waitForFunction(() => !document.querySelector('form[action="/save"]')?.matches('[data-saving], [aria-busy]') && !document.querySelector('button[aria-busy]'));
        await tab.waitForTimeout(300);
        assert.equal(posts.length, 1);
        assert.deepEqual(await sending(tab), OTHER);
        await tab.selectOption('[name="department"]', '1');
        assert.deepEqual(await sending(tab), FULL);
      });
    }
  } finally {
    await browser.close();
    server.close();
  }
});
