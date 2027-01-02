// A table (docs/design/system/README.md, Tables; static/css/ds.css, Table): a real <table class="ui-table"> in a frame
// that scrolls inside itself when it is wider than it, keyboard-reachable (tabindex 0) and named (`label`). Heads on sunken, which
// stay in sight while the page scrolls; a head a person may sort by is a link (aria-sort; the server sorts). Figures right-aligned
// on one line (numeric columns), a row's status as its 4 px edge (critical, warning), a voided row faded, and the row's
// actions in a column that stays at the right edge while the table scrolls. What a row has more to say (`fold`) is a row under it,
// opened by its arrow and printed. On a phone each row is a card, each value under its
// column's name (data-cards, ds.css), so its warning and its actions are in sight; its further values (`later`) open with the same
// arrow; `across` keeps a table that is read across. Every word (the heads, `actionsLabel`, the
// foot) comes from the server.
import { Fragment, useId, useState, type ReactNode } from 'react';

import { widen } from '../../cards.js';
import { HeadHelp } from './How.js';
import { Icon } from './Icon.js';
import { Whole } from './Whole.js';

/** How a column is sorted: the address of the next press, and the way it is sorted now. */
export interface ColumnSort { href: string; direction: 'ascending' | 'descending' | null }

export interface Column<Row> {
  key: string;
  label: ReactNode;
  numeric?: boolean;
  /** what the column's values mean: behind the "?" after its name in the head (How.tsx, HeadHelp) */
  help?: string;
  /** it holds the longest words: room before the others */
  wide?: 'some' | 'long' | undefined;
  /** the cell; without it, row[key] as text */
  render?: (row: Row) => ReactNode;
  /** the first column may head its row (<th scope="row">) */
  rowHeader?: boolean;
  sort?: ColumnSort | null | undefined;
}

/** What a row has more to say than its cells hold: a part per column, under its name. */
export interface FoldPart { key: string; label: string; lines: ReactNode[] }

export interface TableProps<Row> {
  label: string;
  columns: Column<Row>[];
  rows: Row[];
  rowKey: (row: Row) => string;
  rowStatus?: (row: Row) => 'critical' | 'warning' | undefined;
  /** the words of a row's status, read before its first cell (with rowStatus: its glyph is drawn there too) */
  statusLabels?: { critical: string; warning: string };
  /** the row's first cell says its status itself, as a chip with the same glyph: it is not drawn twice */
  statusSaid?: (row: Row) => boolean;
  rowVoided?: (row: Row) => boolean;
  actions?: (row: Row) => ReactNode;
  /** the head of the actions column, for a screen reader ("Actions") */
  actionsLabel?: string;
  /** read across, a value against its neighbours (days, sizes): it stays a table on a phone */
  across?: boolean;
  foot?: ReactNode;
  /** the rows' fold-outs: the word of their arrow ("Details"), the row's name after it, and what each holds */
  fold?: { label: string; name: (row: Row) => string; parts: (row: Row) => FoldPart[] };
  /** the columns whose values a phone's card of the row shows only when it is opened */
  later?: (row: Row) => string[];
}

function cellText<Row>(column: Column<Row>, row: Row): ReactNode {
  if (column.render) return column.render(row);
  const value = (row as Record<string, unknown>)[column.key];
  return value === null || value === undefined ? '' : String(value);
}

function HeadLabel({ label, sort }: { label: ReactNode; sort?: ColumnSort | null | undefined }) {
  if (!sort) return <>{label}</>;
  return (
    <a className="ui-sort" data-sort={sort.direction ?? undefined} href={sort.href}>
      <span>{label}</span><Icon name="chevron-down" />
    </a>
  );
}

export function Table<Row>({ label, columns, rows, rowKey, rowStatus, statusLabels, statusSaid, rowVoided, actions, actionsLabel, across, foot, fold, later }: TableProps<Row>) {
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const own = useId().replace(/[^\w-]/g, '');
  const cards = !across && columns.length + (actions ? 1 : 0) > 2;
  const parts = new Map(fold ? rows.map((row) => [rowKey(row), fold.parts(row)]) : []);
  const folded = rows.some((row) => parts.get(rowKey(row))?.length);
  const turn = (key: string): void => setOpen((now) => {
    const next = new Set(now);
    if (!next.delete(key)) next.add(key);
    return next;
  });
  return (
    <>
      <div className="ui-table-wrap" tabIndex={0} role="group" aria-label={label}>
        <table className="ui-table" data-cards={cards ? '' : undefined} data-folds={folded ? '' : undefined}>
          <thead>
            <tr>
              {columns.map((column) => (
                <th key={column.key} scope="col" className={column.numeric ? 'num' : undefined} data-wide={column.wide} aria-sort={column.sort?.direction ?? undefined}>
                  <HeadLabel label={column.label} sort={column.sort} />
                  {column.help ? <HeadHelp label={String(column.label)} help={column.help} /> : null}
                </th>
              ))}
              {actions ? <th scope="col" className="ui-actions"><span className="sr-only">{actionsLabel}</span></th> : null}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, at) => {
              const key = rowKey(row);
              const status = rowStatus?.(row);
              const more = parts.get(key) ?? [];
              const unseen = new Set(cards ? later?.(row) : []);
              const isOpen = open.has(key);
              const id = `row-${own}-${at}`;
              const done = actions?.(row);
              return (
              <Fragment key={key}>
              <tr data-status={status} data-voided={rowVoided?.(row) ? '' : undefined} data-open={isOpen ? '' : undefined}>
                {columns.map((column, index) => {
                  const marked = index === 0 && status && !statusSaid?.(row) ? (
                    <span className="ui-row-status"><Icon name={status === 'critical' ? 'octagon' : 'alert'} />
                      {statusLabels ? <span className="sr-only">{statusLabels[status]}: </span> : null}</span>
                  ) : null;
                  // the arrow that opens what the row has more to say; on a phone also the values its card leaves out
                  const opener = index === 0 && fold && (more.length || unseen.size) ? (
                    <button type="button" className="ui-row-open" data-phone={more.length ? undefined : ''} aria-expanded={isOpen}
                      aria-controls={more.length ? id : undefined} aria-label={`${fold.label}: ${fold.name(row)}`} title={fold.label} onClick={() => turn(key)}>
                      <Icon name="chevron-down" /><span className="ui-row-open-word">{fold.label}</span>
                    </button>
                  ) : null;
                  const content = <>{opener}{marked}{cellText(column, row)}</>;
                  const className = column.numeric ? 'num' : undefined;
                  const named = cards ? (index > 0 && typeof column.label === 'string' ? column.label : '') : undefined;
                  return column.rowHeader
                    ? <th key={column.key} scope="row" className={className} data-label={named}>{content}</th>
                    : <td key={column.key} className={className} data-label={named} data-later={unseen.has(column.key) ? '' : undefined} ref={cards ? widen : undefined}>{content}</td>;
                })}
                {actions ? <td className="ui-actions" data-label={cards ? '' : undefined}>{done ? <div className="ui-row-actions">{done}</div> : null}</td> : null}
              </tr>
              {more.length ? (
                // under its row, closed until its arrow is pressed; on paper always there (ds.css)
                <tr id={id} className="ui-row-fold" hidden={!isOpen} data-status={status}>
                  <td colSpan={columns.length + (actions ? 1 : 0)}>
                    <dl className="ui-row-parts">
                      {more.map((part) => <div key={part.key}><dt>{part.label}</dt>{part.lines.map((line, n) => <dd key={n}>{line}</dd>)}</div>)}
                    </dl>
                  </td>
                </tr>
              ) : null}
              </Fragment>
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
