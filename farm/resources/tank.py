from django.utils.translation import gettext_lazy as _

from core import audit, listprops as L
from core.crud import NONE, Resource, filter_by

from ..forms import TankForm
from ..forms.loop import said
from ..models import ProductionDepartment, Site, System, Tank
from ..water import points
from .stays import part as stays_part
from .withdrawal_input import WithdrawalInput

# The column the volume line shows: a shape of its own has its volume entered, and the volume the database works out is
# that one, so it is not logged twice.
SHOWN_BY_THE_VOLUME = 'stated_volume_m3'
# The columns the database works out from the measures and the max density (a change of one moves them).
WORKED_OUT = ['volume_m3', 'water_volume_m3', 'max_biomass_kg']


def logged_fields():
    """What the activity log compares for a unit: every column its form saves (TankForm's Meta.fields: a field added to
    the form is logged with it; a hand list once left out the water origin, behaviour catalogue 2-G8) but the stated
    volume, and after the max density the columns worked out with it. Under the model's labels, as ever."""
    saved = [name for name in TankForm.Meta.fields if name != SHOWN_BY_THE_VOLUME]
    after = saved.index('max_density_kg_m3') + 1
    return [*saved[:after], *WORKED_OUT, *saved[after:]]


LOGGED_FIELDS = logged_fields()


class TankResource(WithdrawalInput, Resource):
    model = Tank
    form_class = TankForm
    name, plural = _('unit'), _('units')
    url_prefix = 'tanks'
    search_fields = ['name', 'code', 'regulatory_unit_id']
    list_template = 'farm/tank_list.html'
    icon = 'cylinder'

    @classmethod
    def reached(cls, request, unit):
        """A unit's loop gives the water of a unit without a sample of its own (farm/water/read.py), so moving it into or
        out of a loop moves the degree-days of the withdrawals of every fish it ever held."""
        return {unit.pk}, None

    @classmethod
    def queryset(cls):
        return super().queryset().select_related('production_department__site', 'system')

    @classmethod
    def after_save(cls, request, unit, created):
        """A new unit starts with its sampling points (farm/water/points.py), logged with it."""
        if created:
            points.create_defaults(request.user, unit)

    @classmethod
    def snapshot(cls, unit):
        """The fields under their model labels. A shape of its own has its volume entered: the volume
        line shows it, so the entered one is not logged a second time. With another system, how it was entered (`said`)."""
        return {**audit.snapshot(unit, LOGGED_FIELDS), **said(unit, unit.production_department.site)}

    @classmethod
    def read_parts(cls, request, unit):
        return [stays_part(unit, unit.production_department.site)]

    @classmethod
    def filter_list(cls, request, objects):
        sites = Site.objects.all()
        departments = ProductionDepartment.objects.select_related('site').order_by('site__name', 'name')
        systems = System.objects.select_related('site').order_by('site__name', 'name')
        objects, chosen_site = filter_by(request, objects, 'site', sites, 'production_department__site_id')
        objects, chosen_department = filter_by(
            request, objects, 'production_department', departments, 'production_department_id')
        objects, chosen_system = filter_by(request, objects, 'system', systems, 'system_id', allow_none=True)
        objects, chosen_kind = filter_by(request, objects, 'kind', Tank.Kind.choices, 'kind')
        objects, chosen_status = filter_by(request, objects, 'status', Tank.Status.choices, 'status')
        objects, chosen_water = filter_by(request, objects, 'water_type', Tank.WaterType.choices, 'water_type')
        return objects.order_by('production_department__site__name', 'production_department__name', 'name'), {
            'sites': sites, 'chosen_site': chosen_site,
            'departments': departments, 'chosen_department': chosen_department,
            'systems': systems, 'chosen_system': chosen_system, 'none_value': NONE,
            'kinds': Tank.Kind.choices, 'chosen_kind': chosen_kind,
            'statuses': Tank.Status.choices, 'chosen_status': chosen_status,
            'water_types': Tank.WaterType.choices, 'chosen_water_type': chosen_water,
        }

    # The list in the new look (core/listprops.py), in the classic list's words (farm/tank_list.html).
    search_placeholder = _('Search by name, code or regulatory unit ID')
    empty_text = _('The tanks, ponds and cages fish are held in, each in a production department and, when it has one, a '
                   'system.')

    @classmethod
    def list_filters(cls, view, context):
        department = lambda each: f'{each.site.name} · {each.name}' if each.site else each.name   # noqa: E731
        return [
            L.choice('site', _('Site'), context['chosen_site'],
                     [('', _('All sites')), *((site.pk, site.name) for site in context['sites'])]),
            L.choice('production_department', _('Production department'), context['chosen_department'],
                     [('', _('All production departments')), *((each.pk, department(each)) for each in context['departments'])]),
            L.choice('system', _('System'), context['chosen_system'],
                     [('', _('All systems')), (context['none_value'], _('Not in a system')),
                      *((system.pk, f'{system.site.name} · {system.name}') for system in context['systems'])]),
            L.choice('kind', _('Kind'), context['chosen_kind'], [('', _('All kinds')), *context['kinds']]),
            L.choice('status', _('Status'), context['chosen_status'], [('', _('All statuses')), *context['statuses']]),
            L.choice('water_type', _('Water type'), context['chosen_water_type'],
                     [('', _('All water types')), *context['water_types']]),
        ]

    list_sorts = {'unit': 'name', 'kind': 'kind', 'volume': 'volume_m3', 'density': 'max_density_kg_m3',
                  'biomass': 'max_biomass_kg', 'water_type': 'water_type', 'status': 'status'}

    @classmethod
    def list_rows(cls, view, objects, context):
        from django.template.defaultfilters import floatformat
        from django.urls import reverse
        from django.utils.http import urlencode
        user = view.request.user

        def figure(value):
            return '–' if value is None else floatformat(value, '-2g')

        def name(unit):
            place = unit.production_department
            return L.cell(unit.name, href=L.opens(view, context, unit), strong=True,
                          sub=[' · '.join(part for part in (unit.code, unit.regulatory_unit_id) if part),
                               place.name + (f', {place.site.name}' if place.site else '')],
                          chips=() if place.site else [L.chip('warning', _('No site'))])

        def actions(unit):
            done = []
            if user.has_perm('farm.view_samplingpoint'):
                done.append(L.link(f"{reverse('farm:samplingpoint_list')}?{urlencode({'unit': unit.pk})}",
                                   _('Sampling points of %(name)s') % {'name': unit.name}, 'droplet', word=_('Sampling points')))
            return done + L.edit_delete(view, context, unit, unit.name)

        return {
            'columns': [L.column('unit', _('Unit')), L.column('kind', _('Kind')),
                        L.column('system', _('System')), L.column('volume', _('Volume (m³)'), numeric=True),
                        L.column('density', _('Max density (kg/m³)'), numeric=True),
                        L.column('biomass', _('Max biomass (kg)'), numeric=True),
                        L.column('water_type', _('Water type')), L.column('status', _('Status'))],
            'rows': [L.row(unit.pk, {
                'unit': name(unit),
                'kind': L.cell(unit.get_kind_display(), sub=[unit.subtype()]),
                'system': L.cell(unit.system_said() or '–'),
                'volume': L.cell(figure(unit.volume_m3), sub=[L.named(_('Water volume (m³)'), figure(unit.water_volume_m3))
                                                                     if unit.water_volume_m3 is not None else '']),
                'density': L.cell(figure(unit.max_density_kg_m3)),
                'biomass': L.cell(figure(unit.max_biomass_kg)),
                'water_type': L.cell(unit.get_water_type_display()),
                'status': L.badge(unit.status, unit.get_status_display()),
            }, actions(unit)) for unit in objects],
        }
