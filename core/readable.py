"""One record as it is read: the read page every tab has (core.crud.DetailView, XCK-5), for whoever may read the tab,
from the tab's own form: its inner tabs as the page's parts, each field its label and its stored value in the words and
the language the form writes it, then the record's row lists (a site's contacts) as tables. Nothing here is a second
list of a record's fields: a field a form gets is on the read page the same day.

What a page never shows here: a field the log keeps private (Resource.private_fields: a person's own words) says
"Private text" when it is filled, unless the tab says that who may read the record may read it (Resource.read_private:
the phone of a site's contact); a password box, a hidden field and a page's own question are left out. An empty value is
said as "–", and left out only when the person asks for it (`empties`): what nobody filled in is seen too. Records of a confidential cell are kept out where every
page keeps them out, by the managers the form and the row lists read through (core.sealing).

A tab whose field has no value to say in one line (a card template's layout) words it itself (Resource.read_words), and
one that keeps more than its form shows (a feeding protocol's table) adds it as a part (Resource.read_parts). A figure
nothing works with says "Information only" beside it, as its box on the form does (core.crud.TabbedForm.is_words_only)."""
from decimal import Decimal

from django import forms
from django.utils import formats
from django.utils.encoding import force_str
from django.utils.translation import gettext as _, pgettext

from . import numbers
from .formpanels import list_words
from .formpayload import kind_of, widget_payload
from .links import LinkList

EMPTY = '–'
# The kinds of box that hold nothing of the record: a hidden field, a page's question, a secret.
NOT_A_VALUE = {'hidden', 'hidden_multiple', 'unshown', 'acknowledge', 'password'}


def value(text=None, *, items=None, href=None):
    """One value as crud/_read_value.html draws it: words, a list of words, or a link."""
    items = [str(item) for item in items] if items is not None else None
    text = None if text is None else str(text).strip()
    return {'text': text or None, 'items': items or None, 'href': href if text else None, 'empty': not (text or items)}


def _number(number):
    """A stored number in the language of the page: no zeros at its end (12.500 is 12.5), a whole one as it is typed."""
    return numbers.said(number) if isinstance(number, Decimal) else formats.localize(number)


def _labels(choices, values):
    """The labels of `values` among a field's choices (groups opened), in the choices' order; a stored value no choice
    offers any more is said as it is stored."""
    wanted, found = [str(each) for each in values], {}
    for key, label in choices:
        for one, words in (label if isinstance(label, (list, tuple)) else [(key, label)]):
            if str(one) in wanted:
                found.setdefault(str(one), str(words))
    return [*found.values(), *(each for each in wanted if each not in found)]


def _records(field, stored):
    """The records a choice of records holds: instances as they are, keys looked up among all the field's model's live
    rows (a record the form no longer offers, one closed since, is still the one that is stored)."""
    model, name = field.queryset.model, field.to_field_name or 'pk'
    keys = [each for each in stored if not isinstance(each, model)]
    found = {str(getattr(each, name)): each for each in model._default_manager.filter(**{f'{name}__in': keys})} if keys else {}
    return [each if isinstance(each, model) else found[str(each)] for each in stored
            if isinstance(each, model) or str(each) in found]


def _linked(field, links):
    """A record's links to others (core.links): each with its details and whether it is the primary one."""
    records = {str(each.pk): each for each in field.queryset}
    lines = []
    for link in links or []:
        record = records.get(str(link['pk']))
        if record is None:
            continue
        said = [pgettext('link', 'Primary')] if link.get('primary') else []
        if field.details_form:
            for detail in field.details_form(initial={name: link.get(name) for name in field.detail_names}):
                shown = said_of(detail)
                if shown is not None and not shown['empty']:
                    said.append(f"{detail.label}: {shown['text']}")
        lines.append(f"{record} ({', '.join(str(each) for each in said)})" if said else str(record))
    return lines


def _rights(bound):
    """A role's rights, an area a line: "Sites: Read, Edit"; the areas it gives nothing in are left out."""
    lines = []
    for section in widget_payload(bound)['sections']:
        for area in section['areas']:
            given = [cell['action'] for cell in area['cells'] if cell['option'] and cell['option']['selected']]
            if given:
                lines.append(f"{area['label']}: {', '.join(given)}")
    return lines


def said_of(bound):
    """The value of one field of a form in words (`value`); None for a box that holds no value. The number of a form that was
    sent and is right is the one it was read as, not the text that was typed (a printed report says 7,2 for a typed 7.2)."""
    field, widget, stored = bound.field, bound.field.widget, bound.value()
    sent = getattr(bound.form, 'cleaned_data', {}).get(bound.name) if bound.form.is_bound else None
    if isinstance(sent, (int, float, Decimal)) and not isinstance(sent, bool):
        stored = sent
    kind = kind_of(widget)
    if kind in NOT_A_VALUE:
        return None
    if isinstance(field, LinkList):
        return value(items=_linked(field, stored))
    if kind == 'matrix':
        return value(items=_rights(bound))
    if isinstance(field, forms.ModelMultipleChoiceField):
        return value(items=sorted(field.label_from_instance(each) for each in _records(field, stored or [])))
    if isinstance(field, forms.ModelChoiceField):
        found = _records(field, [stored]) if stored not in (None, '') else []
        return value(field.label_from_instance(found[0]) if found else None)
    if isinstance(field, forms.MultipleChoiceField) or kind in ('checks', 'multiselect'):
        return value(items=_labels(field.choices, stored or []))
    if isinstance(field, forms.NullBooleanField):
        return value(None if stored in (None, '', 'unknown') else _('Yes') if stored in (True, 'true') else _('No'))
    if isinstance(field, forms.BooleanField):
        return value(_('Yes') if stored else _('No'))
    if stored in (None, ''):
        return value()
    if isinstance(field, forms.ChoiceField):
        return value(', '.join(_labels(field.choices, [stored])))
    if kind in ('day', 'moment', 'time'):
        return value(widget.format_value(stored))
    if isinstance(stored, (int, float, Decimal)):
        return value(_number(stored))
    if kind == 'file':
        return value(force_str(stored).rsplit('/', 1)[-1])
    text = force_str(stored)
    if kind == 'email':
        return value(text, href=f'mailto:{text}')
    if kind == 'url':
        return value(text, href=text if text.startswith(('https://', 'http://')) else None)
    if widget.attrs.get('type') == 'tel' or getattr(widget, 'input_type', '') == 'tel':
        return value(text, href=telephone(text))
    return value(text)


def entered(form, names, worded=()):
    """["Label: value", …] of what a person entered in `names` of a sent form, for the page that could not save it; of a field
    whose value is no words of one line (`worded`: a card template's layout) its label alone. Secrets and a page's own
    questions are left out."""
    said = []
    for name in names:
        bound, shown = form[name], said_of(form[name])
        if shown is not None:
            text = ', '.join(shown['items']) if shown['items'] else shown['text'] or EMPTY
            said.append(str(bound.label) if name in worded else f'{bound.label}: {text}')
    return said


def telephone(text):
    """The address that calls a number typed for people to read ("+47 900 00 000"): its digits and its leading plus; None
    for what is no number (words, an extension beside it: calling a wrong number is worse than typing it)."""
    digits = ''.join(each for each in text if each not in ' \u00a0\u202f-().')
    plus = digits.startswith('+')
    rest = digits[1:] if plus else digits
    return f"tel:{'+' if plus else ''}{rest}" if rest.isascii() and rest.isdigit() and len(rest) >= 3 else None


def facts(bounds, private=(), words=None):
    """[{'label', 'value', 'note'}] of fields: a private one filled says "Private text", one the tab words itself its
    words; one nothing works with is noted so."""
    found = []
    for bound in bounds:
        if words and bound.name in words:
            said = words[bound.name]
            said = value(items=said) if isinstance(said, (list, tuple)) else value(said)
        else:
            said = said_of(bound)
        if said is None:
            continue
        if bound.name in private and not said['empty']:
            said = value(_('Private text'))
        only = not said['empty'] and hasattr(bound.form, 'is_words_only') and bound.form.is_words_only(bound.name)
        found.append({'label': str(bound.label), 'value': said, 'note': _('Information only') if only else ''})
    return found


def table(columns, rows):
    """A table of a part: `columns` (label, numeric) and `rows`, each a list of `value`s."""
    return {'columns': [{'label': str(label), 'numeric': bool(numeric)} for label, numeric in columns],
            'rows': [[{'value': cell, 'numeric': bool(column[1])} for cell, column in zip(row, columns, strict=True)]
                     for row in rows]}


def panel_table(drawn):
    """A table block of the record form's panels (core.formpanels.table, core.listprops.cell) as a part's `table`."""
    keys = [column['key'] for column in drawn['columns']]
    return table([(column['label'], column['numeric']) for column in drawn['columns']],
                 [[value(row['cells'][key]['text'] if row['cells'].get(key) else None) for key in keys]
                  for row in drawn['rows']])


def rows_table(row_list, obj, number=None):
    """A record's row list as (a table, its page), the table's columns the row's own boxes under the list's words; None when
    the record has none and cannot have any (a piece of equipment that is no feeder). A history is read page by page, the
    newest rows first (core.crud.RowHistory): `number` is the page asked for."""
    if not row_list.applies_to(obj) and not row_list.rows(obj).exists():
        return None
    (formset, page), named = row_list.read(obj, number), list_words(row_list, obj)['fields']
    shown = [bound for bound in formset.empty_form.visible_fields()
             if bound.name != 'DELETE' and kind_of(bound.field.widget) not in NOT_A_VALUE]
    drawn = table([(named.get(bound.name, bound.label), kind_of(bound.field.widget) == 'number') for bound in shown],
                 [[said_of(row[bound.name]) for bound in shown] for row in formset.initial_forms])
    return drawn, page


def part(key, title, blocks):
    """One part of the page (a plate in the new look, as wide as the page when it holds a table)."""
    return {'key': key, 'title': str(title), 'blocks': blocks,
            'span': '12' if any(block.get('table') is not None for block in blocks) else '6'}


def _tabs(form):
    if hasattr(form, 'tab_list'):
        return form.tab_list()
    return [{'key': 'form', 'label': '', 'fieldsets': [{'label': '', 'fields': form.visible_fields()}]}]


# A record with fewer empty fields is read whole: nothing is offered to leave them out.
FEW_EMPTY = 4


def empties(found):
    """How many fields of a read page's parts are empty, 0 for a few: the page then offers to leave them out (its own press,
    crud/record.html: nothing is left out unasked)."""
    count = sum(fact['value']['empty'] for each in found for block in each['blocks'] for fact in block.get('facts') or ())
    return count if count >= FEW_EMPTY else 0


def parts(resource, request, obj, only=None):
    """The parts of `obj`'s read page in the form's order, the tab's first one first (Resource.read_first); `only`: the
    keys of those another page shows of it (an alarm's: the site's contacts)."""
    form, words = resource.form(request, instance=obj), resource.read_words(obj)
    private = set(resource.private_fields) - set(resource.read_private)
    found = []
    for tab in _tabs(form):
        blocks = [{'label': str(fieldset['label'] or ''), 'facts': shown} for fieldset in tab['fieldsets']
                  for shown in [facts(fieldset['fields'], private, words)] if shown]
        if blocks:
            found.append(part(tab['key'], tab['label'], blocks))
    for row_list in resource.row_lists:
        found_rows = rows_table(row_list, obj, request.GET.get('page'))
        if found_rows is None:
            continue
        drawn, page = found_rows
        title = row_list.title or row_list.label
        own = next((each for each in found if row_list.on_record_tab and each['key'] == row_list.tab), None)
        block = {'label': str(title) if own else '', 'table': drawn}
        if page is not None and page.has_other_pages():
            block |= {'page': page, 'path': request.path}
        if own:
            found[found.index(own)] = part(own['key'], own['title'], [*own['blocks'], block])
        else:
            found.append(part(row_list.key, title, [block]))
    found += resource.read_parts(request, obj)
    found.sort(key=lambda each: each['key'] != resource.read_first)
    return [each for each in found if only is None or each['key'] in only]
