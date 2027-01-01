"""Production › Setup › Reference data › Equipment types: the kinds of equipment the Equipment form offers (EquipmentType),
in the catalogue's order, with the technical fields each has and how many pieces of equipment are of it. A read page: a type
is its fields, which the stored specifications of its equipment are checked against, and its words in every language, so
types are written by migrations (farm/equipment_types.py) and never edited here; the page says what to do when one is
missing. Read with its own right, as the other reference lists. The count is what the Equipment list shows the same person
filtered by the type, and is left out for who may not read equipment."""
from django.contrib.auth.decorators import permission_required
from django.db.models import Count
from django.urls import reverse
from django.utils.translation import gettext, gettext as _

from core import listprops as L, navigation
from core.crud import filter_by, render_page
from core.ui import is_next

from .models import Equipment, EquipmentType

READ = 'farm.view_equipmenttype'
ANY_OTHER = 'other'        # the catalogue's type for equipment that fits none of the others


def technical_fields(kind):
    """What the Technical specifications tab asks of a type, a line per group of the tab: "Performance: Flow rate (m³/h),
    Head (m)"."""
    fields = kind.schema.form_fields()
    lines = []
    for group, _description, names in kind.schema.fieldsets():
        named = ', '.join(str(fields[name].label) for name in names)
        lines.append(f'{group}: {named}' if group else named)
    return lines


@permission_required(READ, raise_exception=True)
def equipment_types(request):
    kinds = EquipmentType.objects.all()
    used = set(kinds.values_list('category', flat=True))
    categories = [(value, str(label)) for value, label in EquipmentType.Category.choices if value in used]
    kinds, category = filter_by(request, kinds, 'category', categories, 'category')
    counts = None
    if request.user.has_perm('farm.view_equipment'):
        counts = dict(Equipment.objects.order_by().values_list('equipment_type').annotate(Count('pk')))
    rows = [{'kind': kind, 'about': gettext(kind.description) if kind.description else '',
             'fields': technical_fields(kind), 'pieces': (counts or {}).get(kind.pk, 0),
             'equipment_url': f"{reverse('farm:equipment_list')}?type={kind.pk}"} for kind in kinds]
    place = navigation.place(READ)
    context = {'title': place.entry.label, 'eyebrow': place.heading, 'rows': rows, 'counted': counts is not None,
               'categories': categories, 'category': category, 'missing': if_missing()}
    if is_next(request):
        return render_page(request, 'crud/list_next.html', {**context, 'group': context['eyebrow'],
                                                            'props': _list_props(request, context)})
    return render_page(request, 'farm/equipment_types.html', context)


def if_missing():
    """What to do when the farm has equipment of a kind that is not here."""
    return _('If a type is missing, choose “%(other)s” on the equipment and tell the platform admin: new types come with an '
             'update of the program.') % {'other': EquipmentType.objects.get(code=ANY_OTHER)}


def _list_props(request, context):
    """The new look's list (the shared list page, core/listprops.py) of the classic page's rows, in its words
    (farm/equipment_types.html)."""
    columns = [L.column('type', _('Type')), L.column('category', _('Category')),
               L.column('fields', _('Technical specifications')),
               *([L.column('pieces', _('Equipment'), numeric=True)] if context['counted'] else []),
               L.column('status', _('Status'))]
    rows = []
    for row in context['rows']:
        kind = row['kind']
        cells = {'type': L.cell(kind, strong=True, sub=[row['about']]),
                 'category': L.cell(kind.get_category_display()),
                 'fields': L.cell(sub=row['fields']),
                 'status': L.badge('active', _('Active')) if kind.is_active else L.badge('inactive', _('Inactive'))}
        if context['counted']:
            cells['pieces'] = L.cell(row['pieces'], href=row['equipment_url'] if row['pieces'] else None)
        rows.append(L.row(kind.pk, cells))
    return L.page_props(
        request, label=context['title'], columns=columns, rows=rows,
        filters=[L.choice('category', _('Category'), context['category'],
                          [('', _('All categories')), *context['categories']])],
        notices=[L.notice('missing', 'info', context['missing'])], empty=_('Nothing yet'))
