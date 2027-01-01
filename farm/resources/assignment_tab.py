"""The assignment tabs of Operations › Feeding: Protocol assignments and Profile assignments (owner decision 16: the
same targets, the same rules, one page format). Each is a Resource of core.crud with `AssignmentTab` mixed in: its
model (farm.models.assignment.TargetedAssignment), the table it assigns and that table's words (`kind`). The list, the
dialog that writes a row per unit chosen, the rows' write path (farm/feeding/assignments.py) and the count of the fish
each row applies to today (the one resolver, farm/feeding/resolve.py) are written once, here; so is Duplicate, the way to
change what is assigned (`DuplicateView`)."""
from functools import reduce
from operator import or_

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Case, F, Q, When
from django.urls import reverse
from django.utils.translation import gettext as _, ngettext

from core import sealing
from core.crud import CreateView, ResourceView, done, filter_by, offered

from ..feeding import assignments
from ..feeding.resolve import Resolver
from ..models import Batch, Site, Tank
from ..stock import read as stock_read
from ..stock.dates import local_today

IN_FORCE, ENDED, PLANNED = 'now', 'ended', 'planned'


class DuplicateView(ResourceView):
    """A draft copy of a protocol or a profile with its table (the add permission), opened for editing. What is refused is said
    on the page of the one it was asked of."""

    action = 'add'
    duplicate = None            # the service's own: (user, record, snapshot) -> the copy

    def get(self, request, pk):
        return done(request, reverse(self.resource.url_name('edit'), args=[pk]))

    def post(self, request, pk):
        r = self.resource
        try:
            copy = self.duplicate(request.user, self.get_object(pk), r.snapshot)
        except ValidationError as error:
            messages.error(request, ' '.join(error.messages))
            return done(request, reverse(r.url_name('edit'), args=[pk]), stay=True)
        messages.success(request, _('Copied as “%(copy)s”, a draft: change it, set it active and assign it.') % {'copy': copy})
        return done(request, reverse(r.url_name('edit'), args=[copy.pk]), stay=True)


class AssignmentCreateView(CreateView):
    """The assignment dialog: a row per unit chosen (or one for a whole batch), written together, each logged."""

    def post(self, request):
        r = self.resource
        form = r.form(request, request.POST)
        if form.sent_before() is not None:                 # the same dialog sent again (core.models.EntryKey)
            return done(request, reverse(r.url_name('list')))
        if not form.is_valid():
            return self.page(form)
        try:
            with transaction.atomic():
                form.note_sent(assignments.save(request.user, form.rows)[0])
        except ValidationError as error:                   # its key stands for another record (EntryKey.note)
            form.add_error(None, error.messages)
            return self.page(form)
        except IntegrityError:
            if form.sent_before() is not None:             # sent twice at once: the other sending wrote them
                return done(request, reverse(r.url_name('list')))
            form.add_error(None, str(r.kind()['meanwhile']))
            return self.page(form)
        messages_of(request, form)
        return done(request, reverse(r.url_name('list')))


def messages_of(request, form):
    from django.contrib import messages
    messages.success(request, ngettext('%(count)d assignment created.', '%(count)d assignments created.',
                                       len(form.rows)) % {'count': len(form.rows)})
    for notice in form.notices():
        messages.warning(request, notice)


class AssignmentTab:
    """What an assignment tab adds to core.crud.Resource. A subclass sets `model`, `subject_model` (the table assigned),
    the forms (`new_form`, `form_class`) and `kind_words` (its table's words: label, all, how, now, search, empty,
    meanwhile)."""

    subject_model = None
    new_form = None
    kind_words = {}
    icon = 'link'
    create_view = AssignmentCreateView
    page_size = 50
    list_template = 'farm/assignment_list.html'

    @classmethod
    def kind(cls):
        return {**cls.kind_words, 'subject': cls.model.SUBJECT}

    @classmethod
    def form(cls, request, *args, **kwargs):
        return (cls.form_class if 'instance' in kwargs else cls.new_form)(*args, **kwargs)

    @classmethod
    def allowed(cls, request, obj, action):
        """A row of a unit whose fish data the person may not read today (a trial's tank they hold the water of) is
        neither changed nor deleted by them, as no row is written into one (REVIEW-1 L10,
        farm.feeding.assignments._refuse_withheld): its edit and delete are refused (403)."""
        return super().allowed(request, obj, action) and not (obj.unit_id and stock_read.withheld([obj.unit]))

    @classmethod
    def queryset(cls):
        """The newest first; a row whose first day is withheld from the person (core.sealing.withheld_days) before them all:
        its place among the others would tell the day."""
        subject = cls.model.SUBJECT
        withheld = [Q(unit_id=unit, valid_from__gte=first, valid_from__lte=min(last, today))
                    for unit, cells in sealing.hidden_cells(cls.model).items() for first, last, today in cells]
        newest = (Case(When(reduce(or_, withheld), then=None), default=F('valid_from')).desc(nulls_first=True)
                  if withheld else '-valid_from')
        return (super().queryset().select_related(f'{subject}__species', 'unit__production_department__site',
                                                  'batch__species')
                .order_by(newest, 'group_id', 'unit__code'))

    @classmethod
    def filter_list(cls, request, objects):
        today, subject = local_today(), cls.model.SUBJECT
        live = cls.model.objects.filter(is_deleted=False)      # those the person may see (core.sealing)
        sites = offered(request, 'site', Site.objects.filter(pk__in=live.values('unit__production_department__site')))
        objects, chosen_site = filter_by(request, objects, 'site', sites, 'unit__production_department__site')
        units = offered(request, 'unit', Tank.all_objects.filter(pk__in=live.values('unit')).order_by('code'), Tank.all_objects)
        objects, chosen_unit = filter_by(request, objects, 'unit', units, 'unit_id')
        batches = offered(request, 'batch', Batch.all_objects.filter(pk__in=live.values('batch')).order_by('-code'), Batch.all_objects)
        objects, chosen_batch = filter_by(request, objects, 'batch', batches, 'batch_id')
        # From `live` too, not a join on `assignments`: a trial's diet assigned only inside its cell is not offered.
        subject_list = offered(request, subject, cls.subject_model.objects.filter(pk__in=live.values(subject)).order_by('name'))
        objects, chosen_subject = filter_by(request, objects, subject, subject_list, f'{subject}_id')
        periods = [(IN_FORCE, _('In force today')), (PLANNED, _('Starting later')), (ENDED, _('Ended'))]
        chosen_period = request.GET.get('period', '')
        if chosen_period == IN_FORCE:
            objects = objects.filter(Q(valid_until__isnull=True) | Q(valid_until__gte=today), valid_from__lte=today)
        elif chosen_period == PLANNED:
            objects = objects.filter(valid_from__gt=today)
        elif chosen_period == ENDED:
            objects = objects.filter(valid_until__lt=today)
        else:
            chosen_period = ''
        return objects, {'sites': sites, 'chosen_site': chosen_site, 'units': units, 'chosen_unit': chosen_unit,
                         'batches': batches, 'chosen_batch': chosen_batch, 'subject_list': subject_list,
                         'chosen_subject': chosen_subject, 'periods': periods, 'chosen_period': chosen_period,
                         'today': today, 'feeds_now': applies_now(cls.model, cls.subject_model, today),
                         'kind': cls.kind(), 'edit_name': cls.url_name('edit'), 'detail_name': cls.url_name('detail'),
                         'delete_name': cls.url_name('delete')}


def applies_now(model, subject_model, today):
    """{assignment id: fish it applies to today}: for every batch in a unit now, the row of `model` that applies to it
    (batch in unit, then unit, then whole batch: the one resolver), so a row read past for a more specific one counts
    no fish."""
    present = stock_read.present('unit_id', 'batch_id').values_list('unit_id', 'batch_id', 'fish')
    rows = list(model.objects.filter(valid_from__lte=today).filter(Q(valid_until__isnull=True)
                                                                   | Q(valid_until__gte=today)))
    species_of = dict(subject_model.all_objects.filter(pk__in={row.subject_id for row in rows})
                      .values_list('pk', 'species_id'))
    resolver = Resolver(rows, model.SUBJECT, species_of, dict(Batch.all_objects.values_list('pk', 'species_id')))
    fed = {}
    for unit_id, batch_id, fish in present:
        row, _skipped = resolver.resolve(unit_id, batch_id, today)
        if row is not None:
            fed[row.pk] = fed.get(row.pk, 0) + fish
    return fed
