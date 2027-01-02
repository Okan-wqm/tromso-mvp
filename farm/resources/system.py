from django.template.defaultfilters import floatformat
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext_lazy as _, ngettext

from core import audit, listprops as L
from core.crud import NONE, Resource, filter_by

from ..forms import SystemForm
from ..forms.loop import said
from ..models import ProductionDepartment, Site, System
from ..stock import loops
from ..templatetags.stock import percent
from ..water import points
from .stays import part as stays_part


def _nested(system):
    """A system's name as the classic list nests it: under its parent a "↳" (an em space more per level deeper)."""
    depth = min(getattr(system, 'depth', 0) or 0, 5)
    return f"{chr(0x2003) * (depth - 1)}↳ {system.name}" if depth else system.name


# What the list says of the hatcheries, nurseries and "other" systems whose water flow is not stated (System.water_flow).
FLOW_UNSTATED = _('It decides whether a salinity measured in the system counts for its units, and whether salt added to one unit reaches the '
                  'others. Until it is stated, salt counts as reaching every unit and no salinity of the system counts.')

# what the list says of a system without a max biomass: none of its fish are compared with anything (XCK-2)
NO_LIMIT = _('No limit set')

# a system's status as its chip in the new look (the classic badge's colour: operational green, the others not)
SYSTEM_CHIP = {'operational': 'ok', 'maintenance': 'warning', 'offline': 'neutral', 'construction': 'neutral'}


class SystemResource(Resource):
    model = System
    form_class = SystemForm
    name, plural = _('system'), _('systems')
    url_prefix = 'systems'
    search_fields = ['name', 'code']
    list_template = 'farm/system_list.html'
    icon = 'waves'

    @classmethod
    def queryset(cls):
        return super().queryset().select_related('site', 'production_department', 'parent')

    @classmethod
    def after_save(cls, request, system, created):
        """A new system starts with its loop point (farm/water/points.py), logged with it."""
        if created:
            points.create_defaults(request.user, system)

    @classmethod
    def snapshot(cls, system):
        """The columns the form saves under their model labels and, with another parent, how it was entered (`said`: no
        columns, so the default's fields of the tabs would not do)."""
        return {**audit.snapshot(system, SystemForm.Meta.fields), **said(system, system.site)}

    @classmethod
    def read_parts(cls, request, system):
        return [stays_part(system, system.site)]

    @classmethod
    def filter_list(cls, request, objects):
        sites, departments = Site.objects.all(), ProductionDepartment.objects.all()
        objects, chosen_site = filter_by(request, objects, 'site', sites, 'site_id')
        objects, chosen_department = filter_by(
            request, objects, 'production_department', departments, 'production_department_id', allow_none=True)
        objects, chosen_status = filter_by(request, objects, 'status', System.Status.choices, 'status')
        return System.in_tree_order(objects), {
            'sites': sites, 'chosen_site': chosen_site,
            'departments': departments, 'chosen_department': chosen_department, 'none_value': NONE,
            'statuses': System.Status.choices, 'chosen_status': chosen_status,
            'without_department': System.objects.filter(production_department__isnull=True).count(),
            # a hatchery's, a nursery's or an "other" system's water flow not stated (System.water_flow_unstated)
            'flow_unstated': list(System.objects.filter(System.flow_unstated())),
            # what each holds of its max biomass now, for who may read the stock (XCK-2)
            'loads': loops.loads() if request.user.has_perm('farm.view_stockoperation') else {},
        }

    # The list in the new look (core/listprops.py), in the classic list's words (farm/system_list.html), with one action
    # more: the system's water history (System › Water, farm:system_water), for a person who may read the water.
    search_placeholder = _('Search by name or code')
    empty_text = _('A system is a RAS, a pond, a cage line or a hatchery on a site; tanks and equipment belong to it.')

    @classmethod
    def list_filters(cls, view, context):
        return [
            L.choice('site', _('Site'), context['chosen_site'],
                     [('', _('All sites')), *((site.pk, site.name) for site in context['sites'])]),
            L.choice('production_department', _('Production department'), context['chosen_department'],
                     [('', _('All production departments')), (context['none_value'], _('Without a production department')),
                      *((department.pk, department.name) for department in context['departments'])]),
            L.choice('status', _('Status'), context['chosen_status'], [('', _('All statuses')), *context['statuses']]),
        ]

    @classmethod
    def list_rows(cls, view, objects, context):
        user = view.request.user

        def figure(value):
            return L.cell('–' if value is None else floatformat(value, '-2g'))

        def biomass(system):
            if system.max_biomass_kg is None:
                return L.cell('–', sub=[NO_LIMIT])
            load = context['loads'].get(system.pk)
            gauge = L.gauge(load.share, percent(load.share), 'warning' if load.is_over else None) \
                if load is not None and load.share is not None else None
            return L.cell(floatformat(system.max_biomass_kg, '-2g'), sub=[load.said] if load is not None else (), gauge=gauge,
                          chips=[L.chip('warning', _('Above its max'))] if load is not None and load.is_over else ())

        def units(system):
            if system.units and user.has_perm('farm.view_tank'):
                return L.cell(system.units, href=f"{reverse('farm:tank_list')}?{urlencode({'system': system.pk})}")
            return L.cell(system.units)

        def actions(system):
            done = []
            if user.has_perm('farm.view_samplingpoint'):
                done.append(L.link(f"{reverse('farm:samplingpoint_list')}?{urlencode({'system': system.pk})}",
                                   _('Sampling points of %(name)s') % {'name': system.name}, 'droplet', word=_('Sampling points')))
            if user.has_perm('farm.view_watermeasurement'):
                done.append(L.link(reverse('farm:system_water', args=[system.pk]),
                                   _('Water of %(name)s') % {'name': system.name}, 'chart-line', word=_('Water')))
            return done + L.edit_delete(view, context, system, system.name)

        notices = []
        if context['without_department']:
            count = context['without_department']
            notices.append(L.notice('without-department', 'warning', ngettext(
                '%(count)s system is not in any production department.',
                '%(count)s systems are not in any production department.', count) % {'count': count},
                link=(f"?{urlencode({'production_department': context['none_value']})}", _('Show them'))))
        if context['flow_unstated']:
            unstated = context['flow_unstated']
            notices.append(L.notice('water-flow', 'warning', ngettext(
                'How the water flows is not stated for %(count)s system: recirculating or flow-through.',
                'How the water flows is not stated for %(count)s systems: recirculating or flow-through.', len(unstated))
                % {'count': len(unstated)}, detail=FLOW_UNSTATED,
                items=[(system.name, view.url('edit', system.pk) if context.get('can_change') else None) for system in unstated]))
        return {
            'columns': [L.column('system', _('System')), L.column('type', _('Type')), L.column('status', _('Status')),
                        L.column('site', _('Site')), L.column('department', _('Production department')),
                        L.column('volume', _('Volume (m³)'), numeric=True),
                        L.column('biomass', _('Max biomass (kg)'), numeric=True),
                        L.column('units', _('Units'), numeric=True)],
            'notices': notices,
            'rows': [L.row(system.pk, {
                # the code and the parent in one line, as the classic page says them; a nested system's depth by "in …"
                'system': L.title(view, context, system, _nested(system), sub=[' · '.join(
                    [system.code, *([_('in %(name)s') % {'name': system.parent.name}] if system.parent else [])])]),
                'type': L.cell(system.get_type_display(), sub=[
                    _('Water flow not stated') if system.water_flow_unstated else
                    system.get_water_flow_display() if System.asks_water_flow(system.type) else '']),
                'status': L.cell(chip=L.chip(SYSTEM_CHIP.get(system.status, 'neutral'), system.get_status_display())),
                'site': L.cell(system.site.name),
                'department': L.cell(system.production_department.name) if system.production_department
                else L.cell(chip=L.chip('warning', _('No production department'))),
                'volume': figure(system.total_volume_m3),
                'biomass': biomass(system),
                'units': units(system),
            }, actions(system)) for system in objects],
        }
