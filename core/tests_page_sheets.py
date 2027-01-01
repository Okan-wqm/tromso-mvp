"""What a page draws, its own sheet and script draw it: a class whose rule is in a page's own sheet (hr.css, tasks.css,
messages.css, the monitoring sheets) is used only where that sheet is loaded, and a page the classic look opens in its dialog
needs none, for a dialog takes a page's content without its head (`modal_base.html`). FPG-3: the card designer was empty in
the dialog; FPG-7 and FPG-14: lists, badges and boxes were drawn bare on the pages that do not load the one sheet with their
rule. Read from the templates and the sheets as they stand, so a new page is held too."""
import re
from importlib import import_module
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.template.loader import get_template
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .crud import Resource

TEMPLATES, SHEETS = Path(settings.BASE_DIR, 'templates'), Path(settings.BASE_DIR, 'static', 'css')
EVERYWHERE = {'base.css', 'ui.css', 'ds.css', 'app.css', 'components.css', 'tw.css', 'fonts.css', 'tokens.css', 'auth.css'}
# A class another sheet names only in passing, or a part only one look draws; each says why it may be used without its sheet.
ALLOWED = {
    ('farm/production_units.html', 'monitor-next.css'), ('farm/production_units_next.html', 'monitor-next.css'),
    # ^ the capacity bar's tick and amber: farm/_capacity_bar.html draws them only for the monitoring card (`tick`)
}
# Dialogs opened from one page alone, which loads the sheet: the page opened by its address loads it itself.
OPENED_FROM = {'messaging/confirm.html': 'messaging/inbox.html', 'messaging/members.html': 'messaging/inbox.html'}


def classes_of(sheet):
    css = re.sub(r'/\*.*?\*/', '', (SHEETS / sheet).read_text(encoding='utf-8'), flags=re.S)
    return {name for selector in re.findall(r'([^{}]+)\{', css) if not selector.strip().startswith('@')
            for name in re.findall(r'\.([A-Za-z][\w-]*)', selector)}


class PageSheetTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.text = {path.relative_to(TEMPLATES).as_posix(): re.sub(r'\{% comment.*?endcomment %\}', '', path.read_text(encoding='utf-8'), flags=re.S)
                    for path in TEMPLATES.rglob('*.html')}
        common = set().union(*(classes_of(name) for name in EVERYWHERE))
        cls.own = {path.name: classes_of(path.name) - common for path in SHEETS.glob('*.css') if path.name not in EVERYWHERE}

    def chain(self, name):
        """The template and those it extends, by name (a page's last one is `base_template`, a variable)."""
        found = [name]
        while match := re.search(r'\{% extends "([^"]+)"', self.text.get(found[-1], '')):
            found.append(match.group(1))
        return found

    def parts(self, name, seen):
        if name in self.text and name not in seen:
            seen.add(name)
            for part in re.findall(r'\{% include "([^"]+)"', self.text[name]):
                self.parts(part, seen)
        return seen

    def test_a_class_of_a_pages_own_sheet_is_used_where_the_sheet_is_loaded(self):
        pages, missing = 0, []
        for name in sorted(name for name, text in self.text.items() if '{% extends' in text):
            chain = self.chain(name)
            drawn = set().union(*(self.parts(each, set()) for each in chain))
            loaded = {sheet for each in chain for sheet in re.findall(r'css/([\w-]+\.css)', self.text.get(each, ''))}
            used = {word for part in drawn for classes in re.findall(r'class="([^"]*)"', self.text[part])
                    for word in re.sub(r'\{[%{].*?[%}]\}', ' ', classes).split()}
            pages += 1
            missing += [f'{name}: {sheet} for {", ".join(sorted(used & own))}' for sheet, own in self.own.items()
                        if used & own and sheet not in loaded and (name, sheet) not in ALLOWED]
        self.assertGreater(pages, 100)
        self.assertEqual(missing, [])

    def test_a_page_written_for_the_dialog_needs_no_head_of_its_own(self):
        needs = r'<script|\{% island |\{% block (?:extra_head|page_styles) %\}(?!\{% endblock)'
        found = {name for name, text in self.text.items() if 'data-modal-close' in text and re.search(needs, text)}
        self.assertEqual(found, set(OPENED_FROM))
        for name, opener in OPENED_FROM.items():
            sheets = set(re.findall(r'css/([\w-]+\.css)', self.text[name]))
            self.assertTrue(sheets)
            self.assertLessEqual(sheets, set(re.findall(r'css/([\w-]+\.css)', self.text[opener])), name)

    def test_a_tabs_form_that_needs_a_head_of_its_own_is_a_page(self):
        """Every tab: its form and read page open in the dialog, so one that fills the head says `form_page`."""
        import_module(settings.ROOT_URLCONF)
        pages = set()
        for tab in Resource.registry:
            for template, is_page in ((tab.form_template, tab.form_page), (tab.detail_template, False)):
                blocks = get_template(template).template.nodelist.get_nodes_by_type(object)
                own = any(getattr(node, 'name', None) in ('extra_head', 'page_styles') for node in blocks)
                with self.subTest(tab=tab.__name__, template=template):
                    self.assertEqual(own, is_page)
                if own:
                    pages.add(tab.__name__)
        self.assertEqual(pages, {'CardTemplateResource'})


class FormPageTests(TestCase):
    """The card template's form, asked for by the dialog, sends the browser to its page; every other tab's opens in it."""

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')

    def test_the_designer_opens_as_a_page_from_every_link(self):
        from monitoring.models import CardTemplate
        mine = CardTemplate.objects.create(name='Mine', layout=CardTemplate.objects.filter(is_builtin=True).first().layout)
        self.client.force_login(self.user)
        for url in (reverse('monitoring:cardtemplate_create'), reverse('monitoring:cardtemplate_edit', args=[mine.pk])):
            with self.subTest(url=url):
                answer = self.client.get(f'{url}?from=list', headers={'X-Modal': '1'})
                self.assertEqual((answer.status_code, answer.get('X-Modal-Redirect')), (204, f'{url}?from=list'))
                page = self.client.get(url)
                self.assertContains(page, 'js/designer')
        self.assertEqual(self.client.get(reverse('farm:site_create'), headers={'X-Modal': '1'}).status_code, 200)
