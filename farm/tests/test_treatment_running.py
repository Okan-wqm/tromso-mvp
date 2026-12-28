"""The Treatments list says "Running" of a course with days still to come (HLT-8), by the clock of its own site, in both
looks: neither ever did, as the page was given no today to compare with."""
from unittest import mock

from django.urls import reverse
from django.utils import timezone

from core.island_props import props_of
from ..health import read
from ..models import Treatment
from .test_health import HealthTestCase


class RunningTests(HealthTestCase):
    def rows(self, **query):
        """{treatment: (the classic row says Running, the new look's chips)}"""
        address = reverse('farm:treatments')
        classic = self.client.get(address, {**query, 'ui': 'classic'})
        new = props_of(self.client.get(address, {**query, 'ui': 'next'}).content.decode(), 'list-page')
        chips = {row['key']: [chip['text'] for chip in row['cells']['days']['chips']] for row in new['table']['rows']}
        said = {str(row['treatment'].pk): row['running'] for row in classic.context['rows']}
        self.assertEqual({key: 'Running' in found for key, found in chips.items()}, said)
        self.assertEqual(classic.content.decode().count('<span class="row-sub">Running</span>'), sum(said.values()))
        return said

    def test_a_course_with_days_to_come_is_running_in_both_looks(self):
        ahead, today, over = (self.treat(self.medicine(f'M{end}', degree_days=5), 6, end) for end in (-5, 0, 2))
        self.assertEqual(self.rows(), {str(ahead.pk): True, str(today.pk): False, str(over.pk): False})

    def test_a_voided_course_runs_no_more(self):
        course = self.treat(self.medicine(degree_days=5), 1, -5)
        Treatment.all_objects.filter(pk=course.pk).update(is_deleted=True, deleted_at=timezone.now(), void_reason='Wrong')
        self.assertEqual(self.rows(voided='1'), {str(course.pk): False})

    def test_by_the_clock_of_the_treated_units_site(self):
        course = self.treat(self.medicine(degree_days=5), 1, -1)
        with mock.patch('farm.stock.dates.site_today', lambda site: self.day(-1) if site == self.bergen else self.today):
            self.assertFalse(read.running(course))                  # tomorrow already there: its last day has come
        with mock.patch('farm.stock.dates.site_today', lambda site: self.today):
            self.assertTrue(read.running(course))
