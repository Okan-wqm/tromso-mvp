// A part of a form that is asked now and then, closed under its name with the names of what is in it
// (core.formpayload.arrange): a tab's rare fields under "More", a rare group or a part of a new record under its own name. The
// server says whether it stands open (something in it is wrong, or a person filled it in). It is a native details: its fields
// are in the form and posted with it, the browser's search opens it, and it is printed open (static/css/ds.css).
// One closed and opened by hand stays so when the form is drawn again in place, a draft's answer (`Folds`).
import { createContext, useContext, type ReactNode } from 'react';

import { FieldMark } from './Field.js';

export interface FoldOf {
  label: string;
  /** the names of what is in it, one that starts with a value with that value */
  holds: string;
  open: boolean;
  /** something in it starts with a value: said on the fold even while it is closed */
  valued: boolean;
  /** everything in it may be left empty: said once, here */
  optional?: boolean;
}

/** What the person opened and closed on this page, by the fold's name. */
export const Folds = createContext<Map<string, boolean>>(new Map());

export function Fold({ id, fold, optional, children }: { id: string; fold: FoldOf; optional: string; children: ReactNode }) {
  const folds = useContext(Folds);
  return (
    <details className="ui-fold" data-wide="" open={fold.open || folds.get(id) || false}
      onToggle={(event) => { folds.set(id, event.currentTarget.open); }}>
      <summary>
        <span className="ui-fold-name">{fold.label}<FieldMark mark={fold.optional ? optional : undefined} /></span>
        <span className="ui-fold-holds">{fold.holds}</span>
      </summary>
      <div className="ui-form-grid">{children}</div>
    </details>
  );
}
