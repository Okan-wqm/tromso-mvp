// A list page (core.crud.ListView behind ?ui=next, core/listprops.py): the toolbar of a tab's list (its search and its
// filters, one GET form: the server reads the address and stays the only source of what is listed), the link tabs of its
// views, its notices, the table with each row's actions, the empty state and the pager. Built once for every list page;
// the server words every label, every cell and every address, and this component only draws them with the library.
// A row's title opens the record's own page (the new record form), never the classic dialog. A row action is a link or a
// small POST form with the page's CSRF token (cancelling a request): the server checks it like the classic page's.
// Rows may come in groups (`groups`, Live sensor values' one plate per device): each group a plate with its own table of the
// shared columns; without groups the page is one table, as before. A page may draw finished charts above its sections and
// its table (`charts`, core/chartprops.py: the growth plan's): loaded only on such a page, so a list without charts never
// loads the chart library.
import { lazy, Suspense, useId, type ReactNode } from 'react';

import { LinkButton } from './Button.js';
import { CellLines, Table, type ColumnSort, type FoldPart } from './Table.js';
import { Whole } from './Whole.js';
import { Chip, type ChipKind } from './Chip.js';
import { Gauge, type GaugeProps } from './Gauge.js';
import { Icon, type IconName } from './Icon.js';
import { Menu } from './Menu.js';
import { Pips, type PipsProps } from './Pips.js';
import { Plate, Plates } from './Plate.js';
import { Timeline, type TimelineProps } from './Timeline.js';
import { EmptyState, LoadingState, Notice, type NoticeTone } from './States.js';
import type { ChartsProps } from './charts-parts.js';
import { LinkTabs, type LinkTab } from './Tabs.js';

export interface ListLink { href: string; label: string }

const Charts = lazy(() => import('./Charts.js').then((module) => ({ default: module.Charts })));

/** One cell: its main text (a link when it opens the record), a sub-line or two, or a status chip. */
export interface ListCell {
  text?: string | null;
  /** the whole of a `text` that is prose and stands cut in the cell: the first thing the row's fold-out says */
  whole?: string;
  href?: string | null;
  strong?: boolean;
  chip?: { kind: ChipKind; text: string } | null;
  /** chips after the text (a "Platform admin" mark), each a word of its own */
  chips?: { kind: ChipKind; text: string }[];
  sub?: string[];
  /** how many of `sub` stand in the line under the value; the others are in the row's fold-out. All of them without it */
  keep?: number;
  /** a line of its own under the sub-lines, in its kind's tone: the value that decided a water value's status
   *  ("worst 20.0 · sample": REVIEW-FINAL-5 F5-6) */
  alert?: { kind: ChipKind; text: string };
  /** a share drawn as a bar with the share in words beside it (a unit's capacity), under the text and its sub-lines */
  gauge?: GaugeProps | null;
  /** a closed disclosure in place of the text: its summary, and its lines shown when opened (a dead letter's payload) */
  details?: { summary: string; lines: string[] } | null;
  /** the text is the row's figure, drawn large (the meal board's next meal: the design's readout) */
  figure?: boolean;
  /** a day's meals as pips before the text (the meal board), with their words */
  pips?: PipsProps | null;
  /** a long explanation the cell keeps without growing (how a water value was worked out: "worked out from the sample", its
   *  formula and inputs): in the row's fold-out, or a closed disclosure under the cell where there is none */
  more?: { summary: string; lines: string[] } | null;
}

function Disclosure({ details, className }: { details: { summary: string; lines: string[] }; className: string }) {
  return (
    <details className={className}>
      <summary>{details.summary}</summary>
      {details.lines.map((line, index) => <span key={index} className="ui-cell-sub">{line}</span>)}
    </details>
  );
}

export interface ListAction {
  kind: 'link' | 'post';
  href: string;
  label: string;
  icon: IconName;
  danger?: boolean;
  /** a post's own fields besides the CSRF token (`next`) */
  fields?: { name: string; value: string }[];
  /** the next thing to do with the row: the first such one stands in it with its word, every other is a line of its menu */
  labelled?: boolean;
  /** the word of its line in the menu ("Edit"), where `label` says the record too ("Edit Tank 1") */
  word?: string;
}

export interface ListRow {
  key: string;
  status?: 'critical' | 'warning' | null;
  voided?: boolean;
  cells: Record<string, ListCell>;
  actions: ListAction[];
  /** the columns whose values a phone's card shows only when it is opened (core/listprops.py `on_a_phone`) */
  later?: string[];
}

/** `wide`: it holds the table's longest words (a reason, a question), so it is given room before the others. */
export interface ListColumn { key: string; label: string; numeric?: boolean; phone?: boolean; folded?: boolean; wide?: 'some' | 'long'; sort?: ColumnSort }

/** A group of the table's rows drawn as a plate of its own (Live sensor values: one per device): its title, chips beside it
 *  (each a word), a meta line, and the keys of its rows in `table.rows` (every row in one group; the columns shared). */
export interface ListGroup {
  key: string;
  title: string;
  chips?: { kind: ChipKind; text: string }[];
  meta?: string | null;
  rows: string[];
}

export interface ListNotice {
  key: string;
  tone: NoticeTone;
  text: string;
  link?: ListLink | null;
  /** more links after the first, " · " between them */
  more?: ListLink[];
  title?: string;
  /** what the notice is about, a line each ("Atlantic salmon (Any water): Oxygen, pH") */
  items?: string[];
  /** a long introduction, cut after its second line on a phone: the words of the button that shows the whole of it */
  fold?: { more: string; less: string } | null;
}

/** The rows drawn as cards: the column whose cell is the card's chip, and the columns drawn in its foot. */
export interface ListCards { chip: string | null; foot: string[] }

export interface ListSection { key: string; title: string; lines: string[]; columns: ListColumn[]; rows: ListRow[] }

export interface ListFilterOption { value: string; label: string }
export interface ListFilter {
  /** a select (the default), a day typed the European way (frontend/date-input.ts tidies it), or a box ticked or not
   *  (`check`: it sends 1 when ticked, `value` is '1' when it is: "Show voided", "Only warnings and criticals") */
  kind?: 'select' | 'day' | 'check';
  name: string;
  label: string;
  value: string;
  placeholder?: string;
  options: ListFilterOption[];
  /** options under group labels (an optgroup each), after `options` */
  groups?: { label: string; options: ListFilterOption[] }[];
  /** one of those used most: it stands in the toolbar's line, the others behind "Filters (n)" */
  often?: boolean;
}

export interface ListTable {
  label: string;
  columns: ListColumn[];
  rows: ListRow[];
  actionsLabel: string;
  /** the word of a row's menu and of its fold-out's arrow */
  moreLabel?: string;
  openLabel?: string;
  across?: boolean;
}

export interface ListPageProps {
  csrfToken: string;
  tabs: { label: string; tabs: LinkTab[] } | null;
  toolbar: {
    label: string;
    search: { name: string; value: string; label: string; placeholder: string } | null;
    /** what the address holds that the form has no control for (a view, a tab): sent again, so a search keeps it */
    keep: { name: string; value: string }[];
    filters: ListFilter[];
    /** what the toolbar says of its filters (core/folded.py `toolbar`): the button they stand behind on a phone (`label`, with the
     *  number in force) and the one the less used stand behind on a desk (`rest`), what is in force as chips with the address that
     *  takes each off, the address without any of it, and what the list covers in words, for paper */
    fold: { label: string | null; rest: string | null; chips: { label: string; href: string | null }[]; clear: ListLink | null; takeOff: string; covered: string } | null;
    /** the sorting as a choice, for a phone, whose cards have no heads */
    sort?: { name: string; label: string; value: string; options: ListFilterOption[] } | null;
    submit: string;
    /** how many rows are shown, and how many are filtered away */
    count?: { text: string; left: boolean } | null;
  };
  /** sentences above the table; one may end in links (Systems' "Show them"; Sampling points' "Show all · Add a point to
   *  it"), have a title and list what it is about (Water limits' fish with no limit) */
  notices: ListNotice[];
  /** lines above the table ("Showing 200 of 250 requests.") */
  lines: string[];
  /** `across`: read across (a day's figures against the day before's), so it stays a table on a phone */
  table: ListTable;
  /** the rows in groups, one plate and table each (optional: without it, one table) */
  groups?: ListGroup[] | null;
  /** the rows as a grid of cards instead of a table (Sites; optional): a card's head the first column's cell with the
   *  chip column's beside it, its facts the other columns (a cell with nothing to say left out), its foot the foot
   *  columns' cells and the row's actions */
  cards?: ListCards | null;
  /** tables of their own above the list, each in a plate of its title with its lines (Sea-lice counts' weekly averages;
   * optional): drawn whether or not the list has rows */
  sections?: ListSection[] | null;
  /** finished charts above the sections and the table (the growth plan's; optional), drawn whether or not the list has rows */
  charts?: ChartsProps | null;
  /** a timeline of the listed rows above the table, in a plate of its title (a channel's bindings over time; optional) */
  timeline?: (TimelineProps & { title: string }) | null;
  /** said when there is no row: "No … yet" with what to do, or "No … match" with the way back */
  empty: { title: string; text: string | null; link: ListLink | null; add: ListLink | null };
  pager: { label: string; range: string; page: string; previous: ListLink | null; next: ListLink | null } | null;
}

/** One cell of a list's table, as the server worded it: also a read-only table of a record's page (core/formpanels.py). `glance`:
 *  what it has more to say stands in its row's fold-out (`foldParts`), not here. */
export function Cell({ cell, glance = false }: { cell: ListCell; glance?: boolean }) {
  if (cell.details) return <Disclosure details={cell.details} className="ui-cell-details" />;
  const text = glance ? cell.text : cell.whole ?? cell.text;
  const main = cell.chip ? <Chip kind={cell.chip.kind}>{cell.chip.text}</Chip>
    : cell.href ? <a href={cell.href}><Whole>{text}</Whole></a> : cell.figure ? <span className="ui-readout">{text}</span> : <Whole>{text}</Whole>;
  const chips = cell.chips?.map((each) => <Chip key={each.text} kind={each.kind}>{each.text}</Chip>);
  const sub = (glance ? cell.sub?.slice(0, cell.keep) : cell.sub)?.join(' · ') || undefined;
  const said = <CellLines strong={Boolean(cell.strong)} main={chips && chips.length ? <>{main} {chips}</> : main} sub={sub} />;
  const lines = cell.alert ? <>{said}<span className="ui-cell-sub ui-cell-alert" data-tone={cell.alert.kind}><Whole>{cell.alert.text}</Whole></span></> : said;
  const more = cell.more && !glance ? <Disclosure details={cell.more} className="ui-cell-details ui-cell-more" /> : null;
  if (cell.pips) return <><Pips {...cell.pips} />{lines}{more}</>;
  if (!cell.gauge) return more ? <>{lines}{more}</> : lines;
  return <>{lines}<span className="ui-cell-sub"><Gauge {...cell.gauge} /></span>{more}</>;
}

/** All that the cell of a column which stands in the fold-out says (core.listprops.column, `folded`), a line each; none for a dash. */
function foldedLines(cell: ListCell): ReactNode[] {
  const text = cell.whole ?? cell.text;
  const main = text && text !== '–' ? [cell.href ? <a key="text" href={cell.href}>{text}</a> : <Whole key="text">{text}</Whole>] : [];
  const marks = [cell.chip, ...(cell.chips ?? []), cell.alert].flatMap((mark) => (mark ? [mark.text] : []));
  return [...main, ...[...marks, ...(cell.gauge ? [cell.gauge.text] : []), ...(cell.sub ?? []), ...(cell.more?.lines ?? [])].map((line, index) => <Whole key={index}>{line}</Whole>)];
}

/** What a row has more to say than its cells hold at a glance, each cell's under its column's name. */
function foldParts(columns: ListColumn[], row: ListRow): FoldPart[] {
  return columns.flatMap((column) => {
    const cell = row.cells[column.key];
    if (column.folded) {
      const lines = cell ? foldedLines(cell) : [];
      return lines.length ? [{ key: column.key, label: column.label, lines }] : [];
    }
    const sub = [...(cell?.whole ? [cell.whole] : []), ...(cell?.keep === undefined ? [] : cell.sub?.slice(cell.keep) ?? [])];
    const parts: FoldPart[] = sub.length ? [{ key: column.key, label: column.label, lines: sub.map((line, index) => <Whole key={index}>{line}</Whole>) }] : [];
    if (cell?.more) parts.push({ key: `${column.key}-more`, label: `${column.label} · ${cell.more.summary}`, lines: cell.more.lines });
    return parts;
  });
}

/** A row's actions: the next thing to do with its word, every other behind one menu, what deletes or voids last (rule R8). */
export function RowActions({ actions, name, more, csrfToken }: { actions: ListAction[]; name: string; more: string; csrfToken: string }) {
  const first = actions.find((action) => action.labelled && !action.danger);
  const rest = actions.filter((action) => action !== first);
  const items = [...rest.filter((action) => !action.danger), ...rest.filter((action) => action.danger)];
  return (
    <>
      {first?.kind === 'link' ? <a className="ui-btn" href={first.href} aria-label={first.word ? first.label : undefined}><Icon name={first.icon} />{first.word ?? first.label}</a> : null}
      {first?.kind === 'post' ? (
        <form method="post" action={first.href}>
          <input type="hidden" name="csrfmiddlewaretoken" value={csrfToken} />
          {first.fields?.map((field) => <input key={field.name} type="hidden" name={field.name} value={field.value} />)}
          <button type="submit" className="ui-btn" aria-label={first.word ? first.label : undefined}><Icon name={first.icon} />{first.word ?? first.label}</button>
        </form>
      ) : null}
      {items.length ? <Menu compact label={more} name={`${more}: ${name}`} items={items} csrfToken={csrfToken} /> : null}
    </>
  );
}

/** What a row is called: its first cell's words. */
const nameOf = (columns: ListColumn[], row: ListRow): string => { const cell = columns[0] && row.cells[columns[0].key]; return cell?.text ?? cell?.chip?.text ?? cell?.sub?.[0] ?? ''; };

function FilterBox({ filter }: { filter: ListFilter }) {
  const often = filter.often ? '' : undefined;
  if (filter.kind === 'check') {
    // on or off ("Show voided"): its word beside the box
    return <label className="ui-check" data-often={often}><input type="checkbox" name={filter.name} value="1" defaultChecked={filter.value === '1'} /> {filter.label}</label>;
  }
  return (
    <label data-often={often}>
      <span>{filter.label}</span>
      {filter.kind === 'day' ? (
        <input type="text" name={filter.name} defaultValue={filter.value} placeholder={filter.placeholder} autoComplete="off" data-date-input="day" />
      ) : (
        <select name={filter.name} defaultValue={filter.value}>
          {filter.options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
          {filter.groups?.map((group) => (
            <optgroup key={group.label} label={group.label}>
              {group.options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
            </optgroup>
          ))}
        </select>
      )}
    </label>
  );
}

/** The list's toolbar, one line (also the Shift schedule's): the search and the filters as one GET form, those used most in the line
 *  and the others behind one button, which on a phone holds them all; under it what is in force, a chip each that is taken off by
 *  a press. The same markup as the server's (templates/ui/_toolbar.html); frontend/filters.ts sends a choice made by hand at
 *  once. The button is a <details> that holds nothing: the style sheet hides what follows it while it is closed, so it needs no script. */
export function ListToolbar({ toolbar }: { toolbar: ListPageProps['toolbar'] }) {
  const { search, filters, keep, fold, sort, count } = toolbar;
  const searchId = useId();
  const counted = count ? <p className="ui-list-count" data-left={count.left ? '' : undefined}>{count.text}</p> : null;
  if (!search && !filters.length) return counted ? <div className="ui-toolbar ui-list-bar">{counted}</div> : null;
  const rest = filters.filter((filter) => !filter.often);
  return (
    <>
      <div className="ui-toolbar ui-list-bar">
        <form method="get" role="search" aria-label={toolbar.label} className="ui-list-filters">
          {keep.map((each, index) => <input key={each.name + index} type="hidden" name={each.name} value={each.value} />)}
          {search ? (
            // the frame is a div (ds.css draws a label holding its control as a labelled filter, label above it)
            <div className="ui-search">
              <Icon name="search" />
              <label className="sr-only" htmlFor={searchId}>{search.label}</label>
              <input id={searchId} type="search" name={search.name} defaultValue={search.value} placeholder={search.placeholder} />
            </div>
          ) : null}
          {filters.filter((filter) => filter.often).map((filter) => <FilterBox key={filter.name} filter={filter} />)}
          <button type="submit" className="ui-btn ui-filters-enter">{toolbar.submit}</button>
          {fold?.label ? (
            <>
              <details className="ui-filters-button" data-phone={fold.rest ? undefined : ''}>
                <summary className="ui-btn">{fold.rest ? <span className="ui-filters-rest">{fold.rest}</span> : null}<span className="ui-filters-all">{fold.label}</span><Icon name="chevron-down" /></summary>
              </details>
              <div className="ui-filters-more">
                {rest.map((filter) => <FilterBox key={filter.name} filter={filter} />)}
                {sort ? (
                  <label className="ui-sort-choice"><span>{sort.label}</span>
                    <select name={sort.name} defaultValue={sort.value}>{sort.options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select>
                  </label>
                ) : null}
                <button type="submit" className="ui-btn">{toolbar.submit}</button>
              </div>
            </>
          ) : null}
        </form>
        {counted}
      </div>
      {fold?.chips.length ? (
        <ul className="ui-in-force">
          {fold.chips.map((chip) => (
            <li key={chip.label}>{chip.href ? <a href={chip.href} title={fold.takeOff}><span className="sr-only">{fold.takeOff}: </span>{chip.label}<Icon name="x" /></a> : <span>{chip.label}</span>}</li>
          ))}
          {fold.clear ? <li><a className="ui-in-force-clear" href={fold.clear.href}>{fold.clear.label}</a></li> : null}
        </ul>
      ) : null}
      {fold?.covered ? <p className="ui-filters-covered">{fold.covered}</p> : null}
    </>
  );
}

function RowsTable({ table, label, rows, csrfToken }: { table: ListTable; label?: string; rows?: ListRow[]; csrfToken: string }) {
  const { columns, moreLabel = '', openLabel } = table;
  const drawn = rows ?? table.rows;
  return (
    <Table<ListRow>
      label={label ?? table.label}
      across={Boolean(table.across)}
      rows={drawn}
      rowKey={(row) => row.key}
      rowStatus={(row) => row.status ?? undefined}
      statusSaid={(row) => Boolean(columns[0] && [row.cells[columns[0].key]?.chip, ...(row.cells[columns[0].key]?.chips ?? [])].some((chip) => chip?.kind === row.status))}
      rowVoided={(row) => Boolean(row.voided)}
      columns={columns.filter((column) => !column.folded).map((column, index) => ({
        key: column.key, label: column.label, numeric: Boolean(column.numeric), wide: column.wide, rowHeader: index === 0, sort: column.sort,
        render: (row: ListRow) => { const cell = row.cells[column.key]; return cell ? <Cell cell={cell} glance={Boolean(openLabel)} /> : null; },
      }))}
      {...(openLabel ? { fold: { label: openLabel, name: (row: ListRow) => nameOf(columns, row), parts: (row: ListRow) => foldParts(columns, row) }, later: (row: ListRow) => row.later ?? [] } : {})}
      {...(drawn.some((row) => row.actions.length) ? {
        actions: (row: ListRow) => (row.actions.length ? <RowActions actions={row.actions} name={nameOf(columns, row)} more={moreLabel} csrfToken={csrfToken} /> : null),
        actionsLabel: table.actionsLabel,
      } : {})}
    />
  );
}

/** The rows in their groups: a plate each, its title, chips and meta in the head, its own table of the shared columns. */
function Groups({ groups, table, csrfToken }: { groups: ListGroup[]; table: ListPageProps['table']; csrfToken: string }) {
  const byKey = new Map(table.rows.map((row) => [row.key, row]));
  return (
    <Plates>
      {groups.map((group) => (
        <Plate key={group.key} title={group.title} {...(group.meta ? { meta: group.meta } : {})}
          {...(group.chips?.length ? { badge: <>{group.chips.map((each) => <Chip key={each.text} kind={each.kind}>{each.text}</Chip>)}</> } : {})}>
          <RowsTable table={table} label={group.title} csrfToken={csrfToken}
            rows={group.rows.flatMap((key) => { const row = byKey.get(key); return row ? [row] : []; })} />
        </Plate>
      ))}
    </Plates>
  );
}

/** A notice of the list: its title, its sentence, its links (" · " between them) and the items it is about. */
function ListNoticeView({ notice }: { notice: ListNotice }) {
  const said = (
    <Notice tone={notice.tone} {...(notice.title ? { title: notice.title } : {})}>
      {notice.text}
      {notice.link ? <> <a href={notice.link.href}>{notice.link.label}</a></> : null}
      {notice.more?.map((link) => <span key={link.href + link.label}> · <a href={link.href}>{link.label}</a></span>)}
      {notice.items?.length ? (
        <ul className="ui-notice-items">
          {notice.items.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      ) : null}
    </Notice>
  );
  if (!notice.fold) return said;
  return (
    <>
      {said}
      <details className="ui-more">
        <summary><span className="ui-more-closed">{notice.fold.more}</span><span className="ui-more-open">{notice.fold.less}</span></summary>
      </details>
    </>
  );
}

/** Whether a cell says anything (a card leaves out a fact with nothing to say, as the classic card does). */
function says(cell: ListCell | undefined): cell is ListCell {
  return Boolean(cell && (cell.text || cell.chip || cell.chips?.length || cell.sub?.length || cell.details));
}

/** The rows as cards of one size in a regular grid: a card's head the first column's cell (its title and code) with the
 *  chip column's cell beside it, its facts the other columns' labels and cells, its foot the foot columns' cells and the
 *  row's actions, kept at the card's bottom. */
function RowCards({ table, cards, csrfToken }: { table: ListTable; cards: ListCards; csrfToken: string }) {
  const { label, columns, rows } = table;
  const [head, ...rest] = columns;
  const facts = rest.filter((column) => column.key !== cards.chip && !cards.foot.includes(column.key));
  return (
    <ul className="ui-list-cards" aria-label={label}>
      {rows.map((row) => {
        const title = head ? row.cells[head.key] : undefined;
        const chip = cards.chip ? row.cells[cards.chip] : undefined;
        return (
          <li key={row.key} className="ui-list-card" data-status={row.status ?? undefined}>
            <div className="ui-list-card-head">
              <h2 className="ui-list-card-title">
                {title?.href ? <a href={title.href}><Whole>{title.text}</Whole></a> : <Whole>{title?.text}</Whole>}
                {title?.sub?.length ? <span className="ui-cell-sub"><Whole>{title.sub.join(' · ')}</Whole></span> : null}
              </h2>
              {says(chip) ? <Cell cell={chip} /> : null}
            </div>
            <dl className="ui-list-card-facts">
              {facts.map((column) => {
                const cell = row.cells[column.key];
                return says(cell) ? <div key={column.key}><dt>{column.label}</dt><dd><Cell cell={cell} /></dd></div> : null;
              })}
            </dl>
            <div className="ui-list-card-foot">
              {cards.foot.map((key) => { const cell = row.cells[key]; return says(cell) ? <span key={key}><Cell cell={cell} /></span> : null; })}
              {row.actions.length ? (
                <span className="ui-list-card-actions">
                  <RowActions actions={row.actions} name={nameOf(columns, row)} more={table.moreLabel ?? ''} csrfToken={csrfToken} />
                </span>
              ) : null}
            </div>
          </li>
        );
      })}
    </ul>
  );
}

export function ListPage({ csrfToken, tabs, toolbar, notices, lines, table, groups, cards, sections, charts, timeline, empty, pager }: ListPageProps) {
  return (
    <>
      {tabs ? <LinkTabs label={tabs.label} tabs={tabs.tabs} /> : null}
      <ListToolbar toolbar={toolbar} />
      {notices.map((notice) => <ListNoticeView key={notice.key} notice={notice} />)}
      {charts && charts.charts.length ? <Suspense fallback={<LoadingState label={charts.label} />}><Charts {...charts} /></Suspense> : null}
      {sections && sections.length ? (
        <Plates>
          {sections.map((section) => (
            <Plate key={section.key} title={section.title}>
              {section.lines.length ? <div className="ui-plate-body">{section.lines.map((line) => <p key={line} className="ui-cell-sub">{line}</p>)}</div> : null}
              <RowsTable table={{ ...table, label: section.title, columns: section.columns, rows: section.rows, across: false }} csrfToken={csrfToken} />
            </Plate>
          ))}
        </Plates>
      ) : null}
      {table.rows.length ? (
        <>
          {timeline ? (
            <Plates>
              <Plate title={timeline.title}><Timeline label={timeline.label} ticks={timeline.ticks} lanes={timeline.lanes} /></Plate>
            </Plates>
          ) : null}
          {lines.map((line) => <p key={line} className="ui-cell-sub">{line}</p>)}
          {cards ? <RowCards table={table} cards={cards} csrfToken={csrfToken} />
            : groups && groups.length ? <Groups groups={groups} table={table} csrfToken={csrfToken} />
            : <RowsTable table={table} csrfToken={csrfToken} />}
          {pager ? (
            <nav className="pager list-pager" aria-label={pager.label}>
              <span>{pager.range}</span>
              <span className="pager-links">
                {pager.previous ? <LinkButton href={pager.previous.href} variant="ghost">{pager.previous.label}</LinkButton> : null}
                <span>{pager.page}</span>
                {pager.next ? <LinkButton href={pager.next.href} variant="ghost">{pager.next.label}</LinkButton> : null}
              </span>
            </nav>
          ) : null}
        </>
      ) : (
        <EmptyState title={empty.title} action={empty.add
          ? <LinkButton href={empty.add.href} variant="primary" icon="plus">{empty.add.label}</LinkButton> : undefined}>
          {empty.text || empty.link ? <>{empty.text}{empty.link ? <> <a href={empty.link.href}>{empty.link.label}</a></> : null}</> : null}
        </EmptyState>
      )}
    </>
  );
}
