"""A sealed model's rows read inside another query (a subquery: Subquery, Exists), as the Users list reads each person's
last password set from the activity log (core.accountmail.with_password_set). The seal is written into the statement
when it is compiled (core.sealing.HiddenRows, core.audit.HiddenEntries, core.versions.HiddenVersions), and a seal's own
subqueries must keep their table names apart from the query they are placed in, however deep it lies: the Users list
failed with "missing FROM-clause entry for table W1" for a reader from whom an experiment is hidden (run 47282840959).
Every model the registry seals (filtered rows, and rows about another record) is read here as a correlated subquery, one
and two levels deep, inside an unsealed and a sealed outer query, by such a reader: each statement must run, and the
seal must have been built for it (a reader from whom nothing is hidden would prove nothing)."""
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import CharField, Exists, OuterRef, Subquery
from django.db.models.functions import Cast
from django.test import TestCase

from core import sealing
from experiments.tests import world
from farm.models import Tank


def correlated(model):
    """The rows of `model` the reader may see (its seal, `sealing.narrow`) whose key, as text, is the outer row's."""
    return (sealing.narrow(sealing.unsealed(model)).annotate(guard_key=Cast('pk', CharField()))
            .filter(guard_key=Cast(OuterRef('pk'), CharField())).order_by().values('pk'))


def nested(model):
    """`correlated(model)` one level further down: inside a query of people correlated to the outer row."""
    people = (get_user_model().objects.annotate(guard_person=Cast('pk', CharField()))
              .filter(guard_person=Cast(OuterRef('pk'), CharField())).filter(Exists(correlated(model))))
    return Exists(people)


def named(model):
    """The keys, as text, of the rows of `model` the reader may see: a read of its own, for `… IN (it)`."""
    return (sealing.narrow(sealing.unsealed(model)).annotate(guard_key=Cast('pk', CharField())).order_by()
            .values('guard_key'))


class SealedSubqueryTests(TestCase):
    maxDiff = None              # every failing statement is named in full

    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)

    def test_every_sealed_model_read_inside_another_query_runs_for_a_reader_with_hidden_work(self):
        seals = [seal for seal in sealing.registry() if seal.mode in (sealing.ROW, sealing.ABOUT)]
        self.assertGreater(len(seals), 10)
        self.assertIn('core.AuditLog', [seal.model._meta.label for seal in seals])
        failed, unbuilt = [], []
        # the student is in no team of the sealed experiment and holds no grant nor Oversee: it is hidden from them
        with sealing.as_viewer(self.student):
            for seal in seals:
                model = seal.model
                with mock.patch.object(sealing, 'hidden', wraps=sealing.hidden) as built:
                    for outer_name, outer in (('people', get_user_model().objects.all()),
                                              ('units', Tank.objects.all())):
                        queries = {
                            'subquery': outer.annotate(guard=Subquery(correlated(model)[:1])),
                            'exists': outer.annotate(guard=Exists(correlated(model))),
                            'two deep': outer.annotate(guard=nested(model)),
                            # a manager's read of the model, resolved against the outer query with the rest of its condition
                            'a list of keys': (outer.annotate(guard=Cast('pk', CharField()))
                                               .filter(guard__in=named(model))),
                        }
                        for kind, query in queries.items():
                            try:
                                with transaction.atomic():
                                    list(query.values_list('pk', 'guard'))
                            except Exception as error:      # every failure named, the run goes on
                                first_line = next(iter(str(error).splitlines()), '')
                                failed.append(f'{model._meta.label} in {outer_name}, {kind}: '
                                              f'{type(error).__name__}: {first_line}')
                if not built.call_count:
                    unbuilt.append(model._meta.label)
        self.assertEqual(failed, [])
        self.assertEqual(unbuilt, [], 'the seal was not built for these: the reader proves nothing about them')
