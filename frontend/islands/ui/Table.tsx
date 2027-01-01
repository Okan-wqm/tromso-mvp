// A table (docs/design/system/README.md, Tables; static/css/ds.css, Table): a real <table class="ui-table"> in a frame
// that scrolls inside itself, keyboard-reachable (tabindex 0) and named (`label`). Heads on sunken, figures right-aligned
// on one line (numeric columns), a row's status as its 4 px edge (critical, warning), a voided row faded, and the row's
// actions in a column that stays at the right edge while the table scrolls. On a phone each row is a card, each value under its
// column's name (data-cards, ds.css), so its warning and its actions are in sight; `across` keeps a table that is read across. Every word (the heads, `actionsLabel`, the
// foot) comes from the server.
import type { ReactNode } from 'react';

import { widen } from '../../cards.js';
import { HeadHelp } from './How.js';
import { Icon } from './Icon.js';
import { Whole } from './Whole.js';

export interface Column<Row> {
  key: string;
  label: ReactNode;
  numeric?: boolean;
  /** what the column's values mean: behind the "?" after its name in the head (How.tsx, HeadHelp) */
  help?: string;
  /** the cell; without it, row[key] as text */
  render?: (row: Row) => ReactNode;
  /** the first column may head its row (<th scope="row">) */
  rowHeader?: boolean;
}

export interface TableProps<Row> {
  label: string;
  columns: Column<Row>[];
  rows: Row[];
  rowKey: (row: Row) => string;
  rowStatus?: (row: Row) => 'critical' | 'warning' | undefined;
  /** the words of a row's status, read before its first cell (with rowStatus: its glyph is drawn there too) */
  statusLabels?: { critical: string; warning: string };
  rowVoided?: (row: Row) => boolean;
  actions?: (row: Row) => ReactNode;
  /** the head of the actions column, for a screen reader ("Actions") */
  actionsLabel?: string;
  /** read across, a value against its neighbours (days, sizes): it stays a table on a phone */
  across?: boolean;
  foot?: ReactNode;
}

function cellText<Row>(column: Column<Row>, row: Row): ReactNode {
  if (column.render) return column.render(row);
  const value = (row as Record<string, unknown>)[column.key];
  return value === null || value === undefined ? '' : String(value);
}

export function Table<Row>({ label, columns, rows, rowKey, rowStatus, statusLabels, rowVoided, actions, actionsLabel, across, foot }: TableProps<Row>) {
  const cards = !across && columns.length + (actions ? 1 : 0) > 2;
  return (
    <>
      <div className="ui-table-wrap" tabIndex={0} role="group" aria-label={label}>
        <table className="ui-table" data-cards={cards ? '' : undefined}>
          <thead>
            <tr>
              {columns.map((column) => (
                <th key={column.key} scope="col" className={column.numeric ? 'num' : undefined}>
                  {column.label}{column.help ? <HeadHelp label={String(column.label)} help={column.help} /> : null}
                </th>
              ))}
              {actions ? <th scope="col" className="ui-actions"><span className="sr-only">{actionsLabel}</span></th> : null}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const status = rowStatus?.(row);
              return (
              <tr key={rowKey(row)} data-status={status} data-voided={rowVoided?.(row) ? '' : undefined}>
                {columns.map((column, index) => {
                  const marked = index === 0 && status ? (
                    <span className="ui-row-status"><Icon name={status === 'critical' ? 'octagon' : 'alert'} />
                      {statusLabels ? <span className="sr-only">{statusLabels[status]}: </span> : null}</span>
                  ) : null;
                  const content = <>{marked}{cellText(column, row)}</>;
                  const className = column.numeric ? 'num' : undefined;
                  const named = cards ? (index > 0 && typeof column.label === 'string' ? column.label : '') : undefined;
                  return column.rowHeader
                    ? <th key={column.key} scope="row" className={className} data-label={named}>{content}</th>
                    : <td key={column.key} className={className} data-label={named} ref={cards ? widen : undefined}>{content}</td>;
                })}
                {actions ? <td className="ui-actions" data-label={cards ? '' : undefined}><div className="ui-row-actions">{actions(row)}</div></td> : null}
              </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {foot ? <div className="ui-table-foot">{foot}</div> : null}
    </>
  );
}

/** A cell's main text with a sub-line under it (a code, a place, a time). */
export function CellLines({ main, sub, strong }: { main: ReactNode; sub?: ReactNode; strong?: boolean }) {
  return (
    <>
      <span className={strong ? 'ui-cell-strong' : undefined}><Whole>{main}</Whole></span>
      {sub ? <span className="ui-cell-sub"><Whole>{sub}</Whole></span> : null}
    </>
  );
}
