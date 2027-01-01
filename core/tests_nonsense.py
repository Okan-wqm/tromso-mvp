"""Nonsense in every form: a figure of thirty digits, a letter where a number belongs, a character no text holds, a day of the
year 1. Whatever is posted, the form answers what is wrong with it and nothing is an error of the server: a person in the
field who leans on a key gets a sentence and not "Server error", and what they had typed is still there.

Every part walks the pages and asks its share of their forms (`of_this_part`), so that they run beside each other."""
import traceback
import zlib
from collections import defaultdict, deque
from html.parser import HTMLParser
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.urls import reverse

from .tests_newlook_coverage import WholeWorld, _seeds, addresses_in, route_of

NONSENSE = ['9' * 30, '-1', 'NaN', '\x00abc', '01.01.0001', '{"a": [1]}', 'x' * 5000]
# The forms of every page (the language, the theme, the way out), and what sends mail or signs the walker out.
NOT_ASKED = {'core:set_language', 'core:set_theme', 'logout', 'password_change'}


class Forms(HTMLParser):
    """The forms of a page: [(method, address, {name: [value]})], as a browser would send them untouched."""

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.found, self.fields, self.choice, self.text, self.numbers = [], None, None, None, set()
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        name, value = attrs.get('name'), attrs.get('value') or ''
        if tag == 'form':
            self.fields = defaultdict(list)
            self.found.append(((attrs.get('method') or 'get').lower(), attrs.get('action') or '', self.fields))
        elif self.fields is None or not name:
            if tag == 'option' and self.choice and ('selected' in attrs or not self.fields[self.choice]):
                self.fields[self.choice] = [value]
        elif tag == 'input' and attrs.get('type') != 'file':
            on = attrs.get('type') not in ('checkbox', 'radio') or 'checked' in attrs
            self.fields[name] += [value] if on else []
            if attrs.get('inputmode') in ('numeric', 'decimal') or attrs.get('type') == 'number':
                self.numbers.add(name)
        elif tag == 'select':
            self.choice = name
            self.fields[name] += []
        elif tag == 'textarea':
            self.text = name
            self.fields[name] = ['']

    def handle_endtag(self, tag):
        if tag == 'form':
            self.fields = None
        if tag == 'select':
            self.choice = None
        if tag == 'textarea':
            self.text = None

    def handle_data(self, data):
        if self.text and self.fields is not None:
            self.fields[self.text][0] += data


class Undone(Exception):
    """Takes back what a post wrote, so the next form finds the world as it was."""


class Walk:
    PARTS, PART = 4, 0

    def of_this_part(self, form):
        return zlib.crc32(f'{form[0]} {form[1]}'.encode()) % self.PARTS == self.PART

    def sent(self, method, address, data):
        """What a form sent answers, nothing of it kept: an error of the server in words, or None."""
        try:
            with transaction.atomic():
                answer = getattr(self.client, method)(address, data)
                raise Undone
        except Undone:
            return f'answers {answer.status_code}' if answer.status_code >= 500 else None
        except Exception as error:
            where = [frame for frame in traceback.extract_tb(error.__traceback__)
                     if frame.filename.startswith(str(settings.BASE_DIR)) and 'tests' not in frame.filename]
            at = f' at {where[-1].filename[len(str(settings.BASE_DIR)) + 1:]}:{where[-1].lineno}' if where else ''
            return f'{type(error).__name__}{at}: {str(error)[:100]!r}'

    def test_every_form_answers_nonsense_with_words(self):
        """One page of every route in the classic look, whose forms are markup (the new look posts the same to the same)."""
        self.client.force_login(self.admin)
        self.client.cookies['ui'] = 'classic'
        queue, opened, asked, wrong = deque([reverse('home'), *_seeds().values()]), set(), set(), []
        while queue:
            address = queue.popleft()
            route = route_of(address)
            if route is None or route in opened or route in NOT_ASKED:
                continue
            opened.add(route)
            answer = self.client.get(address)
            if answer.status_code == 302:
                queue.append(answer['Location'])
            if answer.status_code != 200 or 'html' not in answer.get('Content-Type', ''):
                continue
            html = answer.content.decode()
            queue.extend(addresses_in(html, address))
            forms = Forms(html)
            for method, action, fields in forms.found:
                target = action if action.startswith('/') else urlsplit(address).path + action
                form = (route_of(target), method, tuple(sorted(fields)))
                if form in asked or form[0] in NOT_ASKED or form[0] is None:
                    continue
                asked.add(form)
                if not self.of_this_part(form):
                    continue
                # a list's own count stays: a formset without it is no form of this page
                kept = {name: value for name, value in fields.items() if name.endswith('_FORMS') or name == 'csrfmiddlewaretoken'}
                # Every field nonsense at once, each time another (a form cleans its fields each by itself; a list's filter is
                # read before anything is shown), and a short form's fields one at a time too: a view that reads what was
                # posted without a form goes on past the one it can read.
                for turn in range(2):
                    sent = {name: NONSENSE[(at + len(asked) + 2 * turn) % len(NONSENSE)] for at, name in enumerate(fields)}
                    if said := self.sent(method, target, {**sent, **kept}):
                        wrong.append(f'{form[0]} ({target}), {[(name, value[:12]) for name, value in sent.items()]}: {said}')
                # and the form as it stands but for its figures, each too large to be worked with: what a form works out from
                # them (a last day from a duration) it does before the record is checked
                huge = {name: NONSENSE[0] for name in fields if name in forms.numbers and name not in kept}
                if huge and (said := self.sent(method, target, {**fields, **huge})):
                    wrong.append(f'{form[0]} ({target}), {sorted(huge)} of thirty digits: {said}')
                asks = [name for name in fields if name not in kept]
                for name in asks if method == 'post' and len(asks) <= 3 else ():
                    for value in NONSENSE[:4]:
                        if said := self.sent(method, target, {**fields, name: value}):
                            wrong.append(f'{form[0]} ({target}), {name} {value[:20]!r}: {said}')
        self.assertEqual(wrong, [])
        self.assertGreater(len(asked), 100, 'the walk met the forms')


class NonsenseTests(Walk, WholeWorld):
    pass


class NonsenseSecondTests(Walk, WholeWorld):
    PART = 1


class NonsenseThirdTests(Walk, WholeWorld):
    PART = 2


class NonsenseFourthTests(Walk, WholeWorld):
    PART = 3
