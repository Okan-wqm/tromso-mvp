"""The parts the browser layout test lays out are what the templates print now (core/layout_pages.py): a template changed
without `manage.py layout_pages` fails here, so the browser test never checks markup the pages no longer have."""
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase

from . import layout_pages


class NotBuiltTests(SimpleTestCase):
    def test_without_the_browser_build_it_asks_for_the_build_and_never_for_a_commit(self):
        """The shell then prints no scripts: what it says would be "out of date", and following it would commit a page that
        has none (OPS-18)."""
        for how in ((), ('--check',)):
            with (self.subTest(how=how), mock.patch('core.checks.build_problems', return_value=['js/shell.js is missing']),
                  mock.patch('pathlib.Path.write_text') as written,
                  self.assertRaisesMessage(CommandError, 'js/shell.js is missing. Run `npm ci && npm run build`')):
                call_command('layout_pages', *how, verbosity=0)
            written.assert_not_called()


class LayoutPagesTests(TestCase):
    # A TestCase: the water's freshness rules are the rows the migrations seed, read without a stand-in (the data-layering
    # audit, M-1), and a TestCase runs before any TransactionTestCase empties its worker's database.

    def test_the_committed_parts_are_what_the_templates_print_now(self):
        self.assertEqual(layout_pages.stale(), [], 'run `manage.py layout_pages` and commit the result')
        call_command('layout_pages', '--check', verbosity=0)

    def test_the_parts_are_the_real_templates(self):
        pages = layout_pages.rendered()
        # the meal board's longest ration lines (REVIEW-4 P4-7): a profile's, and a stand-in's with its warning
        self.assertIn('at 11.6 °C, temperature profile Hatchery hall A, winter grow-out', pages['meal.html'])
        self.assertIn('no temperature measured: ration at 10.0 °C, the default setting — record a temperature; the '
                      'temperature profile Hatchery hall A, winter grow-out has no points', pages['meal.html'])
        self.assertNotIn('<span class="ui-sub"></span>', pages['meal.html'])
        self.assertIn('<span class="ui-why warn-text">stand-in temperature</span></th>', pages['meal.html'])
        self.assertIn('class="table-wrap"', pages['stock.html'])
        self.assertIn('class="wq-source"', pages['water.html'])
        self.assertIn('lang="nb"', pages['card-nb.html'])
        self.assertIn('class="form-actions"', pages['approve.html'])
        # the Reports page's strip: twelve link tabs (all, five urgent kinds, six scheduled), the current one a scheduled kind
        self.assertEqual(pages['report-tabs.html'].count('class="ui-tab"'), 12)
        self.assertIn('href="/reports/?kind=smolt" aria-current="page">Smolt', pages['report-tabs.html'])
        for name in ('wall-small-en.html', 'wall-small-tr.html'):
            self.assertIn('data-key="band"', pages[name])
            self.assertEqual(pages[name].count('<article class="monitor-card '), 20)
            self.assertIn('is-fit mw-31 mh-12', pages[name])
            self.assertIn('class="monitor-ph-window', pages[name])
        self.assertIn('lang=', pages['card-nb.html'])
        self.assertNotEqual(pages['wall-small-en.html'], pages['wall-small-tr.html'])
        # the pane of a unit gone into: the dock's own markup around its Big card
        self.assertIn('class="monitor-window monitor-pane"', pages['dock-big-tr.html'])
        self.assertIn('is-fit mw-48 mh-61', pages['dock-big-tr.html'])
        self.assertIn('class="monitor-chart-svg', pages['dock-big-tr.html'])
        self.assertIn('id="open-', pages['wall-small-tr.html'])
        # the strip beside the wall: its units lead to Monitoring; with an open alarm, one link each
        from django.urls import reverse
        monitor, alarms = reverse('monitoring:monitor'), reverse('alarms:alarm_list')
        self.assertIn(f'<a class="ui-strip-item" href="{monitor}" data-strip="alarms" data-status="critical">',
                      pages['strip-units.html'])
        self.assertIn(f'href="{alarms}" data-strip-part="alarms">1 open alarm</a>', pages['strip-split.html'])
        self.assertIn(f'href="{monitor}" data-strip-part="units">', pages['strip-split.html'])
