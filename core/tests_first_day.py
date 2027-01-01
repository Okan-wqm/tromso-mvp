"""The program on a farm's first day: installed, its first admin signed in, and nothing recorded yet, as docs/ops/first-admin.md
leaves it. No site, no supplier, no unit, no feed: every page opens all the same and says what comes first, in both looks."""
import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import NoReverseMatch, get_resolver, reverse

from farm.models import Site

from . import navigation

# Addresses without an argument that are no page of their own: what a page sends with its question, or asks for a part with.
# {route: what it answers to a plain GET on an empty farm}
NO_PAGE = {
    'hr:clock_out_give': 403, 'hr:production_clock_out_give': 403, 'monitoring:pane': 404, 'reports:due_close': 404, 'reports:duty_done': 404,
    'sensors:chart_csv': 400, 'sensors:chart_data': 400, 'sensors:deffeyes_frames': 404, 'sensors:target_charts': 404,
    'sensors:trail': 404,
}


def routes():
    """{route: address} of every named address that takes no argument, but Django's own admin and the way out."""
    found = {}
    for space in (None, *get_resolver().namespace_dict):
        if space == 'admin':
            continue
        resolver = get_resolver().namespace_dict[space][1] if space else get_resolver()
        for name in resolver.reverse_dict:
            if isinstance(name, str) and name != 'logout':
                try:
                    found[f'{space}:{name}' if space else name] = reverse(f'{space}:{name}' if space else name)
                except NoReverseMatch:
                    pass
    return found


class FirstDayTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('first.admin', 'first@example.com', 'x')

    def setUp(self):
        self.client.force_login(self.admin)

    def opens(self, look):
        self.assertFalse(Site.all_objects.exists(), 'the test database holds no farm')
        self.client.cookies['ui'] = look
        wrong, opened = [], 0
        for route, address in sorted(routes().items()):
            answer = self.client.get(address)
            if answer.status_code == 200:
                opened += 1
            elif answer.status_code not in (302, 405) and NO_PAGE.get(route) != answer.status_code:
                wrong.append(f'{route} {address}: {answer.status_code}')
        self.assertEqual(wrong, [])
        self.assertGreater(opened, 100)

    def test_every_page_opens_in_the_new_look(self):
        self.opens('next')

    def test_every_page_opens_in_the_classic_look(self):
        self.opens('classic')

    def test_a_list_with_nothing_to_choose_says_where_it_is_added(self):
        def said(page, perm):
            """How many lists of `page` say where a record of `perm` is added: in the page, or in the JSON an island holds its words in."""
            words = f'There is none to choose yet: add it under {navigation.place(perm).trail}.'
            html = self.client.get(reverse(page)).content.decode()
            return html.count(words) + html.count(json.dumps(words)[1:-1])
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.client.cookies['ui'] = look
                for page in ('farm:productiondepartment_create', 'farm:feeding_round', 'farm:mortality_round', 'farm:water_round'):
                    self.assertEqual(said(page, 'farm.view_site'), 1, page)
                # the store's delivery: its supplier above the lines, a line's place among them
                self.assertTrue(said('inventory:receive', 'farm.view_supplier'))
                self.assertTrue(said('inventory:receive', 'inventory.view_storagelocation'))

    def test_a_list_with_something_or_one_that_may_stay_empty_says_nothing(self):
        Site.objects.create(name='North', code='N', type='land_based')
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.client.cookies['ui'] = look
                self.assertNotContains(self.client.get(reverse('farm:productiondepartment_create')), 'There is none to choose yet')
