// A list of rows in a form (the design's drawer rows; static/css/ds.css, "A list of rows in a form"): a Django formset as
// one table, whatever the list (a site's contacts, a feeder's calibrations, a feeding table's bands, an experiment's
// groups). The management form is kept true (TOTAL_FORMS counts the rows drawn), each row carries its hidden fields and
// its errors, a row may have its own heading (a replicate's name), a row added from the formset's empty form takes the
// focus, and a row's Remove box (its DELETE field) is drawn as the design's x button, the row fading while it is ticked.
// A list over four columns is cards under 640 px (the brief; static/css/ds.css, table[data-cards]): each cell under its
// column's name, never a field past a sideways scroll on a phone. One whose rows are `labelled` (a delivery's line of ten
// fields, which no width holds side by side) is no table: each row is a group of its own, named by its number (`rowName`), its
// fields drawn as the form's own, the ones asked now and then folded last (`more`). Its legend is its name for a screen reader,
// and in sight above it when asked (`caption`: a dialog's lines, as the classic dialog's legend).
// The caller draws each cell's fields (frontend/islands/pages/RecordForm.tsx with the form layer's field components);
// every word comes from the server.
import { Fragment, type ReactNode, useEffect, useRef, useState } from 'react';

import { Heading } from './Heading.js';
import { Icon } from './Icon.js';
import { Notice } from './States.js';

export interface GridRowOf {
  /** the row's own heading (a replicate's name), drawn as its row header */
  head: string | null;
  hidden: { name: string; value: string }[];
  errors: string[];
  cells: ReactNode[];
  /** what a card's row folds last (the fields asked now and then) */
  more?: ReactNode;
}

export interface RowGridProps {
  /** the formset's prefix: its management fields are <prefix>-TOTAL_FORMS, -INITIAL_FORMS, ... */
  prefix: string;
  management: { name: string; value: string }[];
  /** the region's name for a screen reader (the list's legend) */
  legend: string;
  /** the legend in sight above the list too */
  caption?: boolean | undefined;
  /** each row a group of its own, its fields under their names as the form's are */
  labelled?: boolean | undefined;
  /** such a row's name, its number at %(number)s ("Row %(number)s") */
  rowName?: string | undefined;
  /** the heads of the cells' columns; a last cell without a head (the Remove box) gets `removeLabel`, read only */
  columns: string[];
  removeLabel?: string | undefined;
  rows: GridRowOf[];
  /** a row added at a position (the formset's empty form, its __prefix__ put to `index`); null: rows are not added here */
  newRow: ((index: number) => GridRowOf) | null;
  addLabel: string | null;
  emptyText: string;
  errors: string[];
}

/** A row's Remove box as the design's remove button: the formset's DELETE box, its name for a screen reader. */
export function RemoveBox({ name, label, defaultChecked }: { name: string; label: string; defaultChecked?: boolean | undefined }) {
  return (
    <label className="icon-button icon-button-danger ui-row-remove" title={label}>
      <input type="checkbox" className="sr-only" name={name} defaultChecked={defaultChecked} />
      <Icon name="x" /><span className="sr-only">{label}</span>
    </label>
  );
}

export function RowGrid({ prefix, management, legend, caption, labelled, rowName, columns, removeLabel, rows, newRow, addLabel, emptyText, errors }: RowGridProps) {
  const [added, setAdded] = useState(0);
  const body = useRef<HTMLTableSectionElement & HTMLDivElement>(null);
  const grown = useRef(false);
  useEffect(() => {
    if (!grown.current) return;
    grown.current = false;
    body.current?.lastElementChild?.querySelector<HTMLElement>('input:not([type="hidden"]), select, textarea')?.focus();
  }, [added]);
  const all = [...rows, ...(newRow ? Array.from({ length: added }, (_each, index) => newRow(rows.length + index)) : [])];
  const total = `${prefix}-TOTAL_FORMS`;
  const first = all[0];
  const width = first ? first.cells.length + (first.head !== null ? 1 : 0) : columns.length;
  const cards = columns.length > 4;
  const hiddenOf = (row: GridRowOf) => row.hidden.map((each) => <input key={each.name} type="hidden" name={each.name} value={each.value} />);
  const wrongOf = (row: GridRowOf) => (row.errors.length
    ? <ul className="errorlist row-error" data-wide="">{row.errors.map((each) => <li key={each}>{each}</li>)}</ul> : null);
  return (
    <div className={labelled ? 'ui-form-rows' : 'ui-form-grid-rows'} data-wide="">
      {caption ? <Heading className="ui-form-group">{legend}</Heading> : null}
      {errors.length ? <Notice tone="critical"><ul className="errorlist">{errors.map((each) => <li key={each}>{each}</li>)}</ul></Notice> : null}
      {management.map((each) => <input key={each.name} type="hidden" name={each.name} value={each.name === total ? String(all.length) : each.value} />)}
      {all.length && labelled ? (
        <div className="ui-form-cards" ref={body}>
          {all.map((row, index) => (
            <fieldset key={`row-${index}`} className="ui-form-card">
              <legend>{row.head ?? (rowName ?? '%(number)s').replace('%(number)s', String(index + 1))}</legend>
              {hiddenOf(row)}
              <div className="ui-form-grid">{wrongOf(row)}{row.cells.map((cell, at) => <Fragment key={at}>{cell}</Fragment>)}{row.more}</div>
            </fieldset>
          ))}
        </div>
      ) : all.length ? (
        <div className="ui-table-wrap" tabIndex={0} role="group" aria-label={legend}>
          <table className="ui-table grid-table" data-cards={cards ? '' : undefined}>
            <thead><tr>{columns.map((column) => <th key={column} scope="col">{column}</th>)}
              {columns.length < width ? <th scope="col"><span className="sr-only">{removeLabel}</span></th> : null}</tr></thead>
            <tbody ref={body}>
              {all.map((row, index) => {
                const hidden = hiddenOf(row);
                return (
                  <tr key={`row-${index}`}>
                    {row.head !== null ? <th scope="row" data-label={cards ? columns[0] : undefined}>{hidden}{row.head}</th> : null}
                    {row.cells.map((cell, at) => (
                      <td key={at} data-label={cards ? columns[at + (row.head !== null ? 1 : 0)] ?? '' : undefined}>
                        {at === 0 && row.head === null ? hidden : null}
                        {at === 0 ? wrongOf(row) : null}
                        {cell}
                      </td>
                    ))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (emptyText ? <p className="contact-empty">{emptyText}</p> : null)}
      {addLabel !== null ? (
        <div className="ui-form-actions">
          <button type="button" className="ui-btn" data-add-row="" disabled={!newRow}
            onClick={() => { grown.current = true; setAdded(added + 1); }}><Icon name="plus" />{addLabel}</button>
        </div>
      ) : null}
    </div>
  );
}
