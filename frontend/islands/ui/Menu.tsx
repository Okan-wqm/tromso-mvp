// The further actions of a row or a page behind one button, each with its word (static/css/ds.css, Menu; templates/ui/_menu.html
// is the same on the server; frontend/menu.ts puts it at its button). A line is a link or a small form that posts at once; what
// deletes stands last, apart. `compact`: the button is the three dots alone, its name read out (a row's menu on a desk; a phone
// shows its word, ds.css). Every word and address comes from the server, `items` in their order (core/listprops.py `menu`).
import { useId } from 'react';

import { Icon, type IconName } from './Icon.js';

export interface MenuItem {
  kind: 'link' | 'post';
  href: string;
  /** its whole name ("Edit Tank 1"), read out; `word` the word of its line ("Edit"), `label` when there is none */
  label: string;
  word?: string;
  icon?: IconName;
  danger?: boolean;
  fields?: { name: string; value: string }[];
}

function Line({ item, csrfToken }: { item: MenuItem; csrfToken: string }) {
  const inside = <>{item.icon ? <Icon name={item.icon} /> : null}<span>{item.word ?? item.label}</span></>;
  const same = { className: 'ui-menu-item', 'data-danger': item.danger ? '' : undefined, 'aria-label': item.word && item.word !== item.label ? item.label : undefined };
  if (item.kind === 'link') return <a {...same} href={item.href}>{inside}</a>;
  return (
    <form method="post" action={item.href}>
      <input type="hidden" name="csrfmiddlewaretoken" value={csrfToken} />
      {item.fields?.map((field) => <input key={field.name} type="hidden" name={field.name} value={field.value} />)}
      <button {...same} type="submit">{inside}</button>
    </form>
  );
}

export function Menu({ label, name, items, csrfToken, compact }: {
  label: string; name?: string | undefined; items: MenuItem[]; csrfToken: string; compact?: boolean;
}) {
  const id = `menu-${useId().replace(/[^\w-]/g, '')}`;
  return (
    <>
      <button type="button" className="ui-btn ui-menu-open" data-compact={compact ? '' : undefined} popoverTarget={id} aria-label={name} title={compact ? name ?? label : undefined}>
        {compact ? <Icon name="more" /> : null}<span className="ui-menu-word">{label}</span>{compact ? null : <Icon name="chevron-down" />}
      </button>
      <div id={id} popover="auto" className="ui-menu" role="group" aria-label={name ?? label}>
        {items.map((item) => <Line key={item.href + item.label} item={item} csrfToken={csrfToken} />)}
      </div>
    </>
  );
}
