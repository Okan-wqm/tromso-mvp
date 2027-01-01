// How a figure is worked out, what an abbreviation means, what a page is for (static/css/ds.css, "How it is worked out";
// templates/ui/_how.html draws the same on the server): never over the work, always one press away. `How` stands at the
// foot of the table or the plate it explains, closed; the browser's own search finds its words and opens it (a <details>),
// and paper has it open. `HeadHelp` is the "?" beside a column's name on the desk, with that column's own words; a phone's
// cards have no head, so they read the same words in `How`. Every word comes from the server (core.listprops.explained).
import { useId } from 'react';

import { Icon } from './Icon.js';

export interface HowPart { title: string; text: string; items: string[] }
export interface HowProps { label: string; parts: HowPart[] }

export function How({ how }: { how: HowProps | null | undefined }) {
  if (!how) return null;
  return (
    <details className="ui-how">
      <summary><Icon name="info" />{how.label}</summary>
      <dl className="ui-how-parts">
        {how.parts.map((part) => (
          <div key={part.title + part.text}>{part.title ? <dt>{part.title}</dt> : null}<dd>{part.text}{part.items.length ? <ul>{part.items.map((item) => <li key={item}>{item}</li>)}</ul> : null}</dd></div>
        ))}
      </dl>
    </details>
  );
}

/** The "?" of a column's head: its button is named by the column ("Dead fish?"); Escape or a press beside it closes the words. */
export function HeadHelp({ label, help }: { label: string; help: string }) {
  const id = useId();
  return (
    <>
      <button type="button" className="ui-help" popoverTarget={id} aria-label={`${label}?`}><span aria-hidden="true">?</span></button>
      <span id={id} popover="auto" className="ui-help-words"><strong>{label}</strong>{help}</span>
    </>
  );
}
