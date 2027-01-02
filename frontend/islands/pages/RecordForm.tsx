// A tab's create or edit form in the new look (core.crud.FormView.page behind ?ui=next; the design's drawer form): the
// form as core/formpayload.py gives it, drawn field by field with the library's form components, its tabs, the History
// tab of an existing record and its delete link. It posts the same names to the same address; the server is the only
// validator and its errors come back in the next payload. Two behaviours of the old page are kept: a field whose value
// changes the form (`data-refresh`) asks the server for the form again as a draft, drawn in place while the person goes on
// (frontend/redraw.ts), and a select whose options belong to
// another field's value (`data-depends-on`) offers only those. A tab with a form template of its own adds its panels
// (core/formpanels.py): tabs of their own before History, or more on one of the record's tabs after the record's form,
// each a list saved apart (its own form), a table, finished charts (loaded only on a page that has them: a feeding table's
// values over the weight), help, a one-button form or a link; and a refused save may ask the withdrawal guard's question
// above the form (QuestionBox).
import { type FocusEvent, type FormEvent, Fragment, lazy, type ReactNode, Suspense, useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';

import { Boundary } from '../ui/Boundary.js';
import { FormWords, type Wrong } from '../ui/Field.js';
import { Fold, type FoldOf, Folds } from '../ui/Fold.js';
import { tidy } from '../../date-input.js';
import { DRAFT } from '../../redraw.js';
import {
  Acknowledge, AuditItem, Button, Checkbox, CheckboxGroup, Chip, type ChipKind, EmptyState, FieldMark, FileField, FixedField, Heading, type IconName,
  LinkButton, LinkList, List, ListCellView, type ListColumn, ListItem, type ListRow, LoadingState, Notice, PermissionMatrix, RadioGroup,
  RemoveBox, RowGrid, type GridRowOf, SelectField, sendDraft, ServerForm, Table, Tabs, TextField, Within,
} from '../ui/index.js';
import type { ChartsProps } from '../ui/charts-parts.js';

const Charts = lazy(() => import('../ui/Charts.js').then((module) => ({ default: module.Charts })));

type Value = string | number | boolean | null | string[];
interface Said { text?: string; segments?: ({ text: string } | { href: string; label: string })[] }
interface Option { value: string; label: string; selected: boolean; attrs: Record<string, Value> }
interface Widget {
  kind: string; name: string; value: Value; attrs: Record<string, Value>;
  groups?: { label: string | null; options: Option[] }[];
  columns?: string[]; sections?: { label: string; areas: { label: string; notes: string[]; cells: { action: string; said: string; option: Option | null }[] }[] }[];
  rows?: { pk: string; label: string; group: string; id: string; checked: boolean; primary: boolean; details: Field[];
    primarySaid?: string | null }[];
  primary?: boolean; dependsOn?: string; emptyText?: string; areaLabel?: string; shown?: string;
  primaryLabel?: string | null; primaryWords?: string | null; primaryName?: string | null;
  current?: { name: string; href: string | null; clearName: string | null; clearId: string | null; clearLabel: string;
    intro?: string; changeLabel?: string } | null;
}
export interface Field {
  /** what a picklist says that must be answered and lists nothing (core.formpayload.none_yet) */
  noneYet?: string;
  name: string; label: string; help: Said | null; required: boolean; disabled: boolean; fieldset: boolean; errors: string[];
  widget: Widget; initial: { name: string; values: string[] } | null;
  /** how it is asked (core/asking.py): whether it may stay empty; a figure's unit and the label without it; the rest of a long
   * help; a short picklist as buttons; what was filled in for the person; one asked now and then (folded: `Tab.more`) */
  optional?: boolean; unit?: string; words?: string; more?: string; buttons?: boolean; suggested?: string; rare?: boolean;
}
/** A group of a tab: under its heading, or `fold`ed under it; `optional`: every box in it may stay empty, said once. */
interface Fieldset { label: string; help: Said | null; fields: Field[]; fold?: FoldOf; optional?: boolean }
/** `more`: the tab's rare fields, folded last in it; `fold`: the whole part, of a new record's page (`flow`). */
interface Tab { key: string; label: string; help: Said | null; hasErrors: boolean; fieldsets: Fieldset[]; more?: FoldOf; fold?: FoldOf }
interface Entry { key: string; action: string; critical: boolean; by: { before: string; name: string; after: string }; when: string;
  changes: { label: string; old: string | null; new: string | null }[] }

export interface RecordFormProps {
  form: { action: string; multipart: boolean; hidden: { name: string; value: Value; kind: string }[]; errors: string[]; tabs: Tab[] };
  csrfToken: string;
  submit: string;
  cancel: { href: string; label: string };
  optional: string;
  tabsLabel: string;
  hasErrors: string;
  /** the press that shows the rest of a field's long help ("More about this") */
  about?: string;
  /** a new record: its tabs follow one another on one page, so nothing that must be answered is out of sight */
  flow?: boolean;
  /** a refused form: how many things are to be put right, and each box by its name */
  wrong?: Wrong;
  /** the save that goes on with the next one of a round ("Save, then N-06", "Create and add another") */
  again?: { name: string; value: string; label: string };
  /** the tab to open: the tab of the field whose change asked for a draft refresh (a tab with an error comes first) */
  openTab?: string | null;
  delete: { href: string; label: string } | null;
  history: { label: string; intro: string; link: { href: string; label: string } | null; empty: string; critical: string;
    empty_value: string; entries: Entry[] } | null;
  /** what a refused save asks first (the withdrawal guard's question), above the form's tabs */
  question?: Question | null;
  /** what the tab's own form page adds (core/formpanels.py): tabs of their own, or more on one of the record's tabs */
  panels?: Panel[];
  /** what a dialog says before its fields (core.formprops.dialog_props: the unit and its fish, a fast, the record to be
   * voided), drawn first inside the form */
  intro?: Block[];
  /** the submit changes a safety state for good (Void): drawn as the danger button */
  danger?: boolean;
  /** a dialog's rows posted with its form (a transfer's units: core.formpanels.grid), after its fields */
  grid?: GridPart | null;
  /** a dialog's fields after its rows, next to the submit (the box that goes on past a check's warnings) */
  last?: Field[];
  /** what a dialog or a record's form says after its fields and rows, before its submit (what the fields will do: Move
   * device's landing; what an alarm rule would have done), in a polite live region a draft's answer fills */
  after?: Block[];
  /** the field to give the focus to: the one whose change asked for the draft this whole page answers (a draft drawn in place
   * leaves the focus where the person is) */
  focus?: string | null;
  /** the submit is switched off: the dialog says why (an experiment's design with errors cannot start) */
  submitDisabled?: boolean;
  /** what the form says when Esc stopped its save (it may already be recorded) */
  stopped?: string;
}

/** The withdrawal guard's question (core.formpanels.question): the warnings, and the box to go on or why a second person
 * must approve. */
export interface Question {
  title: string; messages: string[]; secondPerson: string | null;
  box: { name: string; value: string; label: string; help: string } | null;
}
/** A part the server draws and draws again while the page is open (core.formpanels.live). */
export interface LiveBlock { kind: 'live'; url: string; seconds: number; loading: string }
/** A list of rows saved as a whole (core.crud.RowList), its own form posted to its own address. */
export interface RowsBlock { kind: 'rows'; action: string; version: Value; save: string; question: Question | null; grid: GridPart }
export type Block =
  | { kind: 'help'; text: string }
  | { kind: 'heading'; text: string }
  | { kind: 'notice'; tone: 'info' | 'warning'; text: string }
  | { kind: 'status'; chip: { kind: ChipKind; text: string }; text: string }
  | { kind: 'table'; label: string; columns: ListColumn[]; rows: ListRow[]; caption?: boolean }
  | { kind: 'checks'; label: string; lines: { text: string; done: boolean; sub: string }[] }
  | { kind: 'post'; action: string; label: string; primary: boolean; fields: { name: string; value: string }[] }
  | { kind: 'link'; href: string; label: string; icon: IconName | null }
  | LiveBlock
  | ButtonPart
  | { kind: 'notices'; title: string; tone: 'warning' | 'critical'; texts: string[] }
  | ({ kind: 'charts' } & ChartsProps)
  | FormBlock
  | RowsBlock;
/** A row of a formset drawn as a table: its own heading (a replicate's name) where it has one, a cell a column; `more`: the
 * rare fields of a row drawn as a card (`labelled`), folded last in it. */
export interface GridRow { head: string | null; hidden: { name: string; value: Value }[]; errors: string[]; cells: Field[][]; more?: FoldOf }
/** A formset as a table (a feeding table's bands, an experiment's groups): core.formpanels.grid. */
export interface GridPart {
  kind: 'grid'; prefix: string; legend: string; columns: string[]; management: { name: string; value: Value }[];
  errors: string[]; rows: GridRow[]; empty: GridRow | null; add: string | null; emptyText: string;
  /** the legend in sight above the rows (a dialog's lines, as the classic dialog's legend) */
  caption?: boolean;
  /** each row a group of its own, its fields as the form's own (a delivery's line of ten), named by its number (`rowName`) */
  labelled?: boolean; rowName?: string;
}
export interface ButtonPart { kind: 'button'; label: string; name: string; value: string; primary: boolean; disabled: boolean }
export type FormPart = { kind: 'fields'; fields: Field[] } | { kind: 'heading'; text: string } | { kind: 'help'; text: string }
  | ButtonPart | GridPart;
/** A form of its own, saved as a whole to its own address (core.formpanels.form). */
export interface FormBlock {
  kind: 'form'; action: string; label: string; hidden: { name: string; value: Value }[]; errors: string[];
  parts: FormPart[]; actions: ButtonPart[];
}
/** A tab of its own (`tab` null), or more on the record's tab `tab`. */
export interface Panel { key: string; label: string | null; tab: string | null; hasErrors: boolean; blocks: Block[] }

/** A help: its words, or its words and its links to the application's own pages (core.formpayload._Segments). */
const text = (said: Said | null): ReactNode => {
  if (!said) return undefined;
  if (said.segments) {
    return said.segments.map((segment, index) => ('href' in segment
      ? <a key={index} href={segment.href}>{segment.label}</a> : <Fragment key={index}>{segment.text}</Fragment>));
  }
  return said.text;
};
const str = (value: Value): string => (value === null || value === undefined || typeof value === 'boolean' ? '' : Array.isArray(value) ? value.join(',') : String(value));
const options = (widget: Widget) => (widget.groups ?? []).flatMap((group) => group.options);
const attr = (widget: Widget, name: string): string | undefined => {
  const value = widget.attrs[name];
  return value === undefined || value === null || value === false ? undefined : String(value);
};

/** Whether a dependent select offers `option` while the field it follows is `chosen` (undefined: not known, all are). */
const offers = (widget: Widget, option: Option, chosen: string | undefined): boolean => !widget.attrs['data-depends-on']
  || !option.attrs['data-group'] || chosen === undefined || String(option.attrs['data-group']).split(' ').includes(chosen);

/** The values of the selects after one changed: a select whose choice no longer fits the one it follows is emptied, and so is
 * the one that follows it (UI-15: a site changed emptied the place and kept the other site's batch). */
function fitted(fields: Field[], values: Record<string, string>): Record<string, string> {
  const next = { ...values };
  for (let changed = true; changed;) {
    changed = false;
    for (const { widget } of fields) {
      if (widget.kind !== 'select' || !widget.attrs['data-depends-on']) continue;
      const offered = options(widget).filter((option) => offers(widget, option, next[String(widget.attrs['data-depends-on'])]));
      if (offered.some((option) => option.value === next[widget.name])) continue;
      const value = offered.find((option) => option.value === '') ? '' : offered[0]?.value ?? '';
      if (value === next[widget.name]) continue;
      next[widget.name] = value;
      changed = true;
    }
  }
  return next;
}

/** One field of the payload, drawn by its kind. `source` is the value of the field a dependent select follows. In a row of
 * a list (`inRow`) a field is named by the list's heading row: its label is for a screen reader, without help or mark, as
 * the old row (crud/_row.html) draws it; a box keeps its words beside it (Remove, Primary). */
export function FieldOf({ field, optional, source, inRow = false }: { field: Field; optional: string;
  source: (name: string) => string | undefined; inRow?: boolean }) {
  const { widget } = field;
  const base = {
    // the unit stands in the box; a screen reader hears it with the name
    name: widget.name, label: field.unit && !inRow ? <>{field.words}<span className="sr-only"> ({field.unit})</span></> : field.label,
    more: inRow ? undefined : field.more, suggested: field.suggested, help: inRow ? field.noneYet : field.noneYet ? <>{text(field.help)} {field.noneYet}</> : text(field.help), errors: field.errors,
    // the control is required as the server drew it (a formset's row is not); whether it may stay empty the server says
    // (core.asking.may_be_empty), in a row of a table nobody: its heading names the column
    required: Boolean(widget.attrs.required), mark: field.optional && !inRow ? optional : undefined, labelHidden: inRow,
  };
  const initial = field.initial ? field.initial.values.map((value) => <input key={value} type="hidden" name={field.initial?.name} value={value} />) : null;
  const disabledText = (): string => {
    if (widget.kind === 'select' || widget.kind === 'multiselect' || widget.kind === 'radio' || widget.kind === 'checks') {
      // the empty choice ('Choose') asks for an answer nobody can give here: nothing chosen is the mark of no value
      return options(widget).filter((option) => option.selected && option.value !== '').map((option) => option.label).join(', ');
    }
    return str(widget.value);
  };
  if (widget.kind === 'output' || (field.disabled && !['matrix', 'links', 'checkbox'].includes(widget.kind))) {
    return <>{<FixedField label={field.label} value={widget.kind === 'output' ? widget.shown ?? str(widget.value) : disabledText() || '–'} help={text(field.help)} more={field.more} />}{initial}</>;
  }
  let control: ReactNode;
  switch (widget.kind) {
    case 'select': {
      const follows = widget.attrs['data-depends-on'];
      const chosen = follows ? source(String(follows)) : undefined;
      const offered = (option: Option) => offers(widget, option, chosen);
      const own = source(widget.name);           // chosen since the form was drawn, still offered (`fitted`)
      const now = options(widget).filter(offered).find((option) => (own === undefined ? option.selected : option.value === own))?.value;
      if (field.buttons && !inRow) {
        control = <RadioGroup {...base} buttons key={widget.name} defaultValue={now} options={options(widget).filter((option) => option.value !== '')
          .map((option) => ({ value: option.value, label: option.label, disabled: Boolean(option.attrs.disabled) }))} />;
        break;
      }
      // each group under its heading, as the old page draws it; an option the server switched off stays off
      const groups = (widget.groups ?? []).map((group) => ({ label: group.label, options: group.options.filter(offered)
        .map((option) => ({ value: option.value, label: option.label, disabled: Boolean(option.attrs.disabled) })) }))
        .filter((group) => group.options.length);
      control = <SelectField {...base} key={follows ? `${widget.name}-${chosen ?? ''}` : widget.name} options={[]} groups={groups}
        defaultValue={now} />;
      break;
    }
    case 'multiselect':
    case 'checks':
      control = <CheckboxGroup {...base} wide options={options(widget).map((option) => ({ value: option.value, label: option.label,
        disabled: Boolean(option.attrs.disabled) }))}
        defaultValues={options(widget).filter((option) => option.selected).map((option) => option.value)} />;
      break;
    case 'radio':
      control = <RadioGroup {...base} options={options(widget).map((option) => ({ value: option.value, label: option.label,
        disabled: Boolean(option.attrs.disabled) }))} defaultValue={options(widget).find((option) => option.selected)?.value} />;
      break;
    case 'checkbox':
      control = <Checkbox {...base} value={widget.value === null ? undefined : str(widget.value)}
        defaultChecked={Boolean(widget.attrs.checked)} disabled={field.disabled} />;
      break;
    case 'acknowledge':
      control = <Acknowledge name={widget.name} title={field.label} label={field.label} value={str(widget.value)}
        defaultChecked={Boolean(widget.attrs.checked)} errors={field.errors}>{text(field.help)}</Acknowledge>;
      break;
    case 'file':
      control = <FileField {...base} wide accept={attr(widget, 'accept')} current={widget.current ? {
        name: widget.current.name, href: widget.current.href ?? undefined, intro: widget.current.intro ?? field.label,
        changeLabel: widget.current.changeLabel, clearName: widget.current.clearName ?? undefined,
        clearLabel: widget.current.clearLabel } : null} />;
      break;
    case 'matrix':
      control = <PermissionMatrix {...base} areaLabel={widget.areaLabel ?? ''} columns={widget.columns ?? []}
        sections={(widget.sections ?? []).map((section) => ({ label: section.label, areas: section.areas.map((area) => ({
          label: area.label, notes: area.notes, cells: area.cells.map((cell) => (cell.option ? {
            action: cell.action, said: cell.said, value: cell.option.value, checked: cell.option.selected, id: String(cell.option.attrs.id ?? ''),
            requires: cell.option.attrs['data-requires'] ? String(cell.option.attrs['data-requires']) : undefined } : null)) })) }))} />;
      break;
    case 'links':
      control = <LinkList {...base} columns={widget.columns ?? []} primary={widget.primary} emptyText={widget.emptyText}
        primaryLabel={widget.primaryLabel ?? undefined} primaryWords={widget.primaryWords ?? undefined}
        group={widget.dependsOn ? source(widget.dependsOn) : undefined}
        rows={(widget.rows ?? []).map((row) => ({ pk: row.pk, label: row.label, group: row.group, checked: row.checked,
          primary: row.primary, said: row.primarySaid ?? undefined, details: row.details.map((detail) => <FieldOf key={detail.name} field={detail} optional={optional} source={source} />) }))} />;
      break;
    case 'hidden':
    case 'unshown':
      control = <input type="hidden" name={widget.name} value={str(widget.value)} />;
      break;
    default: {
      control = <TextField {...base} defaultValue={str(widget.value)} multiline={widget.kind === 'textarea'}
        wide={widget.kind === 'textarea'} placeholder={attr(widget, 'placeholder')}
        type={(['email', 'url', 'password'] as const).find((kind) => kind === widget.kind) ?? (widget.attrs.type === 'tel' ? 'tel' : 'text')}
        keys={(['decimal', 'numeric'] as const).find((keys) => keys === widget.attrs.inputmode) ?? (widget.kind === 'number' ? 'decimal' : undefined)}
        unit={inRow ? undefined : field.unit} code={widget.attrs['data-uppercase'] !== undefined || widget.attrs['data-code'] !== undefined} min={attr(widget, 'min')} max={attr(widget, 'max')} step={attr(widget, 'step')}
        sign={attr(widget, 'data-sign')} maxLength={attr(widget, 'maxlength') ? Number(attr(widget, 'maxlength')) : undefined}
        autoComplete={attr(widget, 'autocomplete')} uppercase={widget.attrs['data-uppercase'] !== undefined}
        dateInput={(['day', 'time', 'moment'] as const).find((kind) => kind === widget.kind)} />;
    }
  }
  return <>{control}{initial}</>;
}

/** The browser's own change event under the returned element (a box left with a new value, a choice made), not React's
 * onChange (each key typed): a draft refresh waits until the field is done, as the old page's (components.ts) does. */
function useChange(handler: (target: HTMLInputElement | HTMLSelectElement, trusted: boolean) => void) {
  const holder = useRef<HTMLDivElement>(null);
  const latest = useRef(handler);
  latest.current = handler;
  useEffect(() => {
    const node = holder.current;
    if (!node) return undefined;
    const listen = (event: Event) => latest.current(event.target as HTMLInputElement | HTMLSelectElement, event.isTrusted);
    node.addEventListener('change', listen);
    return () => node.removeEventListener('change', listen);
  }, []);
  return holder;
}


/** A date box left: its day, time or moment put dd.mm.yyyy, HH:MM (frontend/date-input.ts), as the old page's date box does. */
function tidied(event: FocusEvent<HTMLDivElement>) {
  const target = event.target as HTMLInputElement;
  const kind = target.dataset?.dateInput;
  if (kind) target.value = tidy(target.value, kind);
}

/** The withdrawal guard's question (farm/_withdrawal_change.html): the warnings, and the box whose value is their
 * fingerprint, so changed warnings are asked again; or, when a second person must approve, why a tick cannot go past. */
export function QuestionBox({ question }: { question: Question }) {
  const warnings = <ul role="list">{question.messages.map((message) => <li key={message}>{message}</li>)}</ul>;
  if (!question.box) {
    return (
      <Notice tone="critical" title={question.title}>
        {warnings}
        {question.secondPerson ? <p className="form-error">{question.secondPerson}</p> : null}
      </Notice>
    );
  }
  return (
    <Acknowledge name={question.box.name} title={question.title} label={question.box.label} value={question.box.value}
      help={question.box.help}>{warnings}</Acknowledge>
  );
}

/** A block of the page's panels that is a form of its own: drawn again from the page the server answered with (`turn` counts
 * them), the page's other forms left as they are. */
function useBlock<B extends FormBlock | RowsBlock>(given: B): [{ block: B; turn: number }, (props: unknown) => boolean] {
  const [state, draw] = useState({ block: given, turn: 0 });
  const redrawn = (props: unknown): boolean => {
    const next = ((props as RecordFormProps).panels ?? []).flatMap((panel) => panel.blocks)
      .find((each): each is B => each.kind === given.kind && (each as B).action === given.action);
    if (next) flushSync(() => draw((was) => ({ block: next, turn: was.turn + 1 })));
    return Boolean(next);
  };
  return [state, redrawn];
}

/** A list of rows saved as a whole, its own form (crud/_row_list.html): the record's version travels with it, so a save
 * based on an outdated record is refused; one row of a list may be its primary one (a contact), ticking it unticks the
 * others, as on the old page. */
function RowsForm({ block: given, label, csrfToken, optional }: { block: RowsBlock; label: string; csrfToken: string; optional: string }) {
  const [{ block, turn }, redrawn] = useBlock(given);
  const { grid } = block;
  const primary = (grid.empty?.cells.flat() ?? []).filter((field) => field.widget.attrs['data-primary'] !== undefined)
    .map((field) => field.widget.name.slice(field.widget.name.lastIndexOf('-')));
  const ticked = (event: FormEvent<HTMLDivElement>) => {
    const box = event.target as HTMLInputElement;
    const suffix = primary.find((each) => box.name?.endsWith(each));
    if (!suffix || !box.checked) return;
    box.form?.querySelectorAll<HTMLInputElement>('input[type="checkbox"]').forEach((other) => {
      if (other !== box && other.name.endsWith(suffix)) other.checked = false;
    });
  };
  return (
    <ServerForm action={block.action} csrfToken={csrfToken} label={label} noValidate redrawn={redrawn}
      actions={<Button variant="primary" type="submit">{block.save}</Button>}>
      <div key={turn} className="ui-form-rows" data-wide="" onChange={ticked} onBlur={tidied}>
        {block.version !== null ? <input type="hidden" name="version" value={str(block.version)} /> : null}
        {block.question ? <QuestionBox question={block.question} /> : null}
        <GridOf optional={optional} part={grid} />
      </div>
    </ServerForm>
  );
}

const buttonOf = (part: ButtonPart) => (
  <Button key={`${part.name}-${part.value}-${part.label}`} variant={part.primary ? 'primary' : 'secondary'} type="submit"
    {...(part.name ? { name: part.name, value: part.value } : {})} isDisabled={part.disabled}>{part.label}</Button>
);

/** A formset of the payload (core.formpanels.grid) drawn by the library's one list of rows (ui/RowGrid.tsx): each cell's
 * fields by the form layer, a row's DELETE field as the design's remove button. */
function GridOf({ part, optional }: { part: GridPart; optional: string }) {
  const inRow = !part.labelled;
  const fieldOf = (field: Field) => (field.widget.name.endsWith('-DELETE')
    ? <RemoveBox key={field.name} name={field.widget.name} label={field.label} defaultChecked={Boolean(field.widget.attrs.checked)} />
    : <FieldOf key={field.name} field={field} optional={optional} source={() => undefined} inRow={inRow} />);
  const rowOf = (row: GridRow): GridRowOf => ({
    head: row.head, errors: row.errors,
    hidden: row.hidden.map((each) => ({ name: each.name, value: str(each.value) })),
    cells: row.cells.map((cell) => cell.filter((field) => !row.more || !field.rare).map(fieldOf)).filter((cell) => inRow || cell.length),
    more: row.more ? <Fold id={`${row.cells[0]?.[0]?.name ?? part.prefix}-more`} fold={row.more} optional={optional}>
      {row.cells.flat().filter((field) => field.rare).map(fieldOf)}</Fold> : undefined,
  });
  const { empty } = part;
  return (
    <RowGrid prefix={part.prefix} legend={part.legend} caption={Boolean(part.caption)} labelled={Boolean(part.labelled)} rowName={part.rowName} columns={part.columns} errors={part.errors} emptyText={part.emptyText}
      management={part.management.map((each) => ({ name: each.name, value: str(each.value) }))}
      removeLabel={part.rows[0]?.cells.at(-1)?.[0]?.label ?? empty?.cells.at(-1)?.[0]?.label}
      rows={part.rows.map(rowOf)} addLabel={part.add}
      newRow={empty ? (index) => rowOf(JSON.parse(JSON.stringify(empty).replace(/__prefix__/g, String(index))) as GridRow) : null} />
  );
}

/** A form of its own on the record's page (a feeding table, an experiment's design or places), saved as a whole. A field
 * that changes the form itself (data-refresh: the temperature columns, a factor's name) asks for it again as a draft,
 * nothing saved; only this form of the page is drawn again (its fields made anew by `turn`: what the server answered is what
 * they hold). */
function OwnForm({ block: given, csrfToken, optional }: { block: FormBlock; csrfToken: string; optional: string }) {
  const [{ block, turn }, redrawn] = useBlock(given);
  // the fields that change the form itself, by name, with their marker (the widget's data-refresh: the field components
  // draw no data attribute of their own)
  const refresh = new Map(block.parts.flatMap((part) => (part.kind === 'fields' ? part.fields
    : part.kind === 'grid' ? part.rows.flatMap((row) => row.cells.flat()) : []))
    .filter((field) => field.widget.attrs['data-refresh']).map((field) => [field.widget.name, String(field.widget.attrs['data-refresh'])]));
  const holder = useChange((target, trusted) => {
    const marker = refresh.get(target.name);
    if (marker && target.form) sendDraft(target.form, marker, target.name, trusted);
  });
  return (
    <ServerForm action={block.action} csrfToken={csrfToken} label={block.label} formErrors={block.errors} noValidate
      redrawn={redrawn} actions={<>{block.actions.map(buttonOf)}</>}>
      {block.hidden.map((hidden) => <input key={hidden.name} type="hidden" name={hidden.name} value={str(hidden.value)} />)}
      <div className="ui-form-own" data-wide="" ref={holder} onBlur={tidied}>
        <Fragment key={turn}>{block.parts.map((part, index) => {
          switch (part.kind) {
            case 'fields':
              return <div key={index} className="ui-form-grid">{part.fields.map((field) => <FieldOf key={field.name} field={field} optional={optional} source={() => undefined} />)}</div>;
            case 'heading':
              return <Heading key={index} className="ui-form-group">{part.text}</Heading>;
            case 'help':
              return <p key={index} className="help">{part.text}</p>;
            case 'button':
              return <p key={index}>{buttonOf(part)}</p>;
            case 'grid':
              return <GridOf key={index} part={part} optional={optional} />;
            default:
              return null;
          }
        })}</Fragment>
      </div>
    </ServerForm>
  );
}

/** A part of the panel the server draws: frontend/poll.ts asks for it at once and then every so often, and puts the answer in
 * the place of the words that stand here. The island tells it that the part is there (`poll:watch`). */
function LivePart({ block }: { block: LiveBlock }) {
  const part = useRef<HTMLDivElement>(null);
  useEffect(() => { part.current?.dispatchEvent(new CustomEvent('poll:watch', { bubbles: true })); }, []);
  return (
    <div ref={part} data-poll={block.url} data-poll-every={block.seconds} data-poll-state="loading" data-poll-skip-same="">
      <p className="help">{block.loading}</p>
    </div>
  );
}

/** One block of a panel, drawn with the library. */
function BlockOf({ block, label, csrfToken, optional }: { block: Block; label: string; csrfToken: string; optional: string }) {
  switch (block.kind) {
    case 'help':
      return <p className="help">{block.text}</p>;
    case 'heading':
      return <Heading className="ui-form-group">{block.text}</Heading>;
    case 'notice':
      // an info notice is a sentence to read (a message quoted, a fact of the dialog), never a pending state: the info
      // glyph, not neutral's hourglass; its own line breaks kept (a message of several lines)
      return (
        <Notice tone={block.tone === 'warning' ? 'warning' : 'info'}>
          {block.text.split('\n').map((line, index) => <Fragment key={index}>{index ? <br /> : null}{line}</Fragment>)}
        </Notice>
      );
    case 'status':
      return <p><Chip kind={block.chip.kind}>{block.chip.text}</Chip> {block.text}</p>;
    case 'table':
      return (
        <>
        {block.caption ? <Heading className="ui-form-group">{block.label}</Heading> : null}
        <Table<ListRow> label={block.label} rows={block.rows} rowKey={(row) => row.key}
          columns={block.columns.map((column, index) => ({ key: column.key, label: column.label, numeric: Boolean(column.numeric),
            rowHeader: index === 0, render: (row: ListRow) => { const cell = row.cells[column.key]; return cell ? <ListCellView cell={cell} /> : null; } }))} />
        </>
      );
    case 'checks':
      return (
        <List label={block.label}>
          {block.lines.map((line, index) => (
            <ListItem key={`${index}-${line.text}`} main={<><span aria-hidden="true">{line.done ? '☑' : '☐'}</span> {line.text}</>}
              sub={line.sub || undefined} />
          ))}
        </List>
      );
    case 'post':
      return (
        <ServerForm action={block.action} csrfToken={csrfToken} label={block.label} bar={false}
          actions={<Button variant={block.primary ? 'primary' : 'secondary'} type="submit">{block.label}</Button>}>
          {block.fields.map((field) => <input key={field.name} type="hidden" name={field.name} value={field.value} />)}
        </ServerForm>
      );
    case 'link':
      return <p><LinkButton href={block.href} {...(block.icon ? { icon: block.icon } : {})}>{block.label}</LinkButton></p>;
    case 'live':
      return <LivePart block={block} />;
    case 'button':
      return <p>{buttonOf(block)}</p>;
    case 'rows':
      return <RowsForm block={block} label={label} csrfToken={csrfToken} optional={optional} />;
    case 'notices':
      return (
        <Notice tone={block.tone} title={block.title}>
          <ul role="list">{block.texts.map((each) => <li key={each}>{each}</li>)}</ul>
        </Notice>
      );
    case 'form':
      return <OwnForm block={block} csrfToken={csrfToken} optional={optional} />;
    case 'charts':
      return <Boundary><Suspense fallback={<LoadingState label={block.label} />}><Charts {...block} /></Suspense></Boundary>;
    default:
      return null;
  }
}

function PanelBlocks({ panel, label, csrfToken, optional }: { panel: Panel; label: string; csrfToken: string; optional: string }) {
  return <div className="ui-form-panel">{panel.blocks.map((block, index) => <BlockOf key={`${block.kind}-${index}`} block={block} label={label} csrfToken={csrfToken} optional={optional} />)}</div>;
}

/** The record's form page. The answer to a draft of the record's form, or to a save the server refused, draws that form again
 * in place (`turn` counts them); the page's other forms (its panels), its history and its delete link stay as they are, with
 * what was typed in them. */
export function RecordForm(given: RecordFormProps) {
  const [{ props, turn, refused }, draw] = useState({ props: given, turn: 0, refused: 0 });
  const redrawn = (next: unknown, wrong: boolean): boolean => {
    const answer = next as RecordFormProps;
    if (answer.form?.action !== props.form.action) return false;
    flushSync(() => draw((was) => ({ turn: was.turn + 1, refused: wrong ? was.turn + 1 : was.refused, props: { ...answer, csrfToken: was.props.csrfToken, focus: null,
      ...(was.props.panels ? { panels: was.props.panels } : {}), history: was.props.history, delete: was.props.delete } })));
    return true;
  };
  return <FormPage {...props} turn={turn} refused={refused} redrawn={redrawn} />;
}

function FormPage({ form, csrfToken, submit, cancel, optional, tabsLabel, hasErrors, openTab, delete: remove, history,
  question, panels = [], intro = [], danger = false, grid = null, last = [], after = [], focus = null, submitDisabled = false, stopped,
  about, flow = false, wrong: refusal, again, turn, refused, redrawn }: RecordFormProps & { turn: number; refused: number; redrawn: (props: unknown, refused: boolean) => boolean }) {
  const fields = form.tabs.flatMap((tab) => tab.fieldsets.flatMap((fieldset) => fieldset.fields));
  const initialValues: Record<string, string> = {};
  for (const field of fields) {
    if (field.widget.kind === 'select') initialValues[field.widget.name] = options(field.widget).find((option) => option.selected)?.value ?? '';
  }
  // the choices made since the form was drawn; one drawn again starts from the server's answer
  const [chosen, choose] = useState({ turn, values: initialValues });
  const values = chosen.turn === turn ? chosen.values : initialValues;
  const refresh = new Set(fields.filter((field) => field.widget.attrs['data-refresh']).map((field) => field.widget.name));
  const changed = (event: FormEvent<HTMLDivElement>) => {
    const target = event.target as HTMLInputElement | HTMLSelectElement;
    if (!target.name || !(target instanceof HTMLSelectElement || target.type === 'radio')) return;
    const { name, value } = target;
    choose((was) => ({ turn, values: fitted(fields, { ...(was.turn === turn ? was.values : initialValues), [name]: value }) }));
  };
  // The old page's draft refresh (TabbedForm.refresh_on): the form again with what was entered, nothing saved.
  const holder = useChange((target, trusted) => {
    if (target.name && refresh.has(target.name) && target.form) sendDraft(target.form, DRAFT, target.name, trusted);
  });
  // A whole page that answers a draft (the server had something else to say than the form): the field that changed has the focus.
  useEffect(() => {
    if (focus) holder.current?.closest('form')?.querySelector<HTMLElement>(`[name="${CSS.escape(focus)}"]`)?.focus();
  }, [focus, holder]);
  // What the fields will do (`after`) fills its polite live region a moment after the page is drawn, so a screen reader
  // says it after a draft's answer too: a region drawn with its words already in it is not announced.
  const [said, say] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => say(true), 100);
    return () => window.clearTimeout(timer);
  }, []);
  const left = tidied;
  const folds = useRef(new Map<string, boolean>());         // what was opened by hand, kept when the form is drawn again
  const fieldOf = (field: Field) => <FieldOf key={field.name} field={field} optional={optional} source={(name) => values[name]} />;
  // A tab is the design's field grid; a group of fields (Fieldset) heads its fields across the grid, one that is rarely asked is
  // folded under its name, and the tab's rare fields are folded last in it.
  const group = (fieldset: Fieldset) => {
    const body = <>{fieldset.help ? <p className="help" data-wide="">{text(fieldset.help)}</p> : null}{fieldset.fields.filter((field) => !field.rare).map(fieldOf)}</>;
    return fieldset.fold ? <Fold id={fieldset.label} fold={fieldset.fold} optional={optional}>{body}</Fold> : (
      <>{fieldset.label ? <Heading className="ui-form-group">{fieldset.label}<FieldMark mark={fieldset.optional ? optional : undefined} /></Heading> : null}{body}</>);
  };
  const inside = (tab: Tab) => (
    <>
      {tab.help ? <p className="help" data-wide="">{text(tab.help)}</p> : null}
      {tab.fieldsets.map((fieldset, index) => <Fragment key={fieldset.label || `plain-${index}`}>{group(fieldset)}</Fragment>)}
      {tab.more ? <Fold id={`${tab.key}-more`} fold={tab.more} optional={optional}>
        {tab.fieldsets.flatMap((fieldset) => fieldset.fields.filter((field) => field.rare)).map(fieldOf)}</Fold> : null}
    </>
  );
  const panel = (tab: Tab) => <div className="ui-form-grid">{inside(tab)}</div>;
  // A new record: its parts one under another, each under its name; one with nothing that must be answered is folded.
  const part = (tab: Tab) => (tab.fold ? <Fold key={tab.key} id={tab.key} fold={tab.fold} optional={optional}><Within>{inside(tab)}</Within></Fold> : (
    <section key={tab.key} className="ui-form-part" aria-label={tab.label}>
      <Heading>{tab.label}</Heading>
      <Within>{panel(tab)}</Within>
    </section>));
  const items = form.tabs.map((tab) => ({ id: tab.key, label: tab.hasErrors ? <>{tab.label}<span className="sr-only"> {hasErrors}</span></> : tab.label,
    content: panel(tab), ...(tab.hasErrors ? { count: <Chip kind="critical">!</Chip> } : {}) }));
  if (history) {
    items.push({ id: 'history', label: history.label, content: (
      <>
        <p className="help">{history.intro}{history.link ? <> <a href={history.link.href}>{history.link.label}</a></> : null}</p>
        {history.entries.length ? (
          <List ordered label={history.label}>
            {history.entries.map((entry) => (
              <AuditItem key={entry.key} action={entry.action} record="" status={entry.critical ? 'critical' : undefined}
                critical={entry.critical ? <Chip kind="critical">{history.critical}</Chip> : undefined}
                who={<>{entry.by.before} <strong>{entry.by.name}</strong> {entry.by.after} · {entry.when}</>}>
                {entry.changes.length ? (
                  <dl className="ui-changes">
                    {entry.changes.map((change) => (
                      <div key={change.label}>
                        <dt>{change.label}</dt>
                        <dd>{change.old !== null ? <><del>{change.old ?? history.empty_value}</del> → </> : null}
                          <ins>{change.new ?? history.empty_value}</ins></dd>
                      </div>
                    ))}
                  </dl>
                ) : null}
              </AuditItem>
            ))}
          </List>
        ) : <EmptyState title={history.empty} />}
      </>
    ) });
  }
  // The tab's own panels: a tab of its own after the record's tabs and before History (crud/form.html's extra_tabs), or
  // more on one of the record's tabs, after the record's form (extra_panels: a list is a form of its own, never inside
  // the record's).
  const own = panels.filter((each) => !each.tab || !form.tabs.some((tab) => tab.key === each.tab));
  const onTab = panels.filter((each) => !own.includes(each));
  const at = history ? items.length - 1 : items.length;
  items.splice(at, 0, ...own.map((each) => ({
    id: each.key, label: each.hasErrors ? <>{each.label}<span className="sr-only"> {hasErrors}</span></> : each.label ?? each.key,
    content: <PanelBlocks panel={each} label={each.label ?? submit} csrfToken={csrfToken} optional={optional} />,
    ...(each.hasErrors ? { count: <Chip kind="critical">!</Chip> } : {}) })));
  const recordTabs = new Set(form.tabs.map((tab) => tab.key));
  const opened = (key: string | null | undefined) => (key && items.some((item) => item.id === key) ? key : undefined);
  const first = opened(openTab) ?? items[0]?.id ?? '';
  // the tab with what is wrong opens, of the page as it came and of every save refused since (`refused`)
  const wrong = form.tabs.find((tab) => tab.hasErrors)?.key ?? own.find((each) => each.hasErrors)?.key;
  const [wanted, want] = useState({ refused, key: wrong ?? first });
  const select = (key: string) => want({ refused, key });
  const selected = opened(wanted.refused === refused ? wanted.key : wrong ?? wanted.key) ?? first;   // or a tab the form has no more
  const tabbed = !flow && items.length > 1;
  const recordForm = (body: ReactNode) => (<>
    <ServerForm action={form.action} csrfToken={csrfToken} formErrors={form.errors} label={submit} multipart={form.multipart} noValidate
      redrawn={redrawn} stopped={stopped} wrong={refusal} actions={<>
        <LinkButton href={cancel.href}>{cancel.label}</LinkButton>
        {again ? <Button type="submit" name={again.name} value={again.value} isDisabled={submitDisabled}>{again.label}</Button> : null}
        <Button variant={danger ? 'danger' : 'primary'} type="submit" isDisabled={submitDisabled}>{submit}</Button>
      </>}>
      {form.hidden.map((hidden) => <input key={`${hidden.name}-${turn}`} type="hidden" name={hidden.name} value={str(hidden.value)} />)}
      {intro.length ? <div data-wide="" data-worked-out=""><PanelBlocks panel={{ key: 'intro', label: null, tab: null, hasErrors: false, blocks: intro }}
        label={submit} csrfToken={csrfToken} optional={optional} /></div> : null}
      {question ? <div key={`question-${turn}`} data-wide=""><QuestionBox question={question} /></div> : null}
      <div className="ui-form-body" data-wide="" ref={holder} onChange={changed} onBlur={left}><Fragment key={turn}>{body}</Fragment></div>
      {grid ? <div key={`grid-${turn}`} data-wide=""><GridOf part={grid} optional={optional} /></div> : null}
      {after.length ? <div data-wide="" aria-live="polite">{said ? <PanelBlocks panel={{ key: 'after', label: null, tab: null, hasErrors: false, blocks: after }}
        label={submit} csrfToken={csrfToken} optional={optional} /> : null}</div> : null}
      {last.length ? <div key={`last-${turn}`} className="ui-form-grid" data-wide="">{last.map(fieldOf)}</div> : null}
    </ServerForm>
    {/* apart from the form: never beside Save */}
    {remove ? <p className="ui-form-end"><LinkButton href={remove.href} variant="danger-text">{remove.label}</LinkButton></p> : null}
  </>);
  // more on a record's tab: in sight while that tab is (every tab's while there are no tabs)
  const extras = onTab.map((each) => (
    <div key={`on-${each.key}`} hidden={tabbed && selected !== each.tab ? true : undefined}>
      <PanelBlocks panel={each} label={each.label ?? submit} csrfToken={csrfToken} optional={optional} />
    </div>
  ));
  // the page's words for every form of its panels too (an own form has no props of its own for them, review D5-5)
  const words = { stopped, about };
  const page = (body: ReactNode) => <FormWords.Provider value={words}><Folds.Provider value={folds.current}>{body}</Folds.Provider></FormWords.Provider>;
  if (flow) return page(<>{recordForm(form.tabs.map(part))}{extras}</>);
  if (!tabbed) return page(<>{recordForm(items[0]?.content)}{extras}</>);
  return page(
    <Tabs label={tabsLabel} items={items} keepMounted selected={selected} onChange={select}
      layout={(panel) => (
        <>
          {/* the record's form and its actions stand with the record's own tabs; a list's tab has its own Save */}
          <div hidden={recordTabs.has(selected) ? undefined : true}>
            {recordForm(items.filter((item) => recordTabs.has(item.id)).map((item) => panel(item.id)))}
          </div>
          {extras}
          {items.filter((item) => !recordTabs.has(item.id)).map((item) => panel(item.id))}
        </>
      )} />
  );
}
