"""Every key a page's island is sent is one its script reads (XCK-15): a key nobody reads is an address or a word worked
out for nothing on every page, and looks like a control that was forgotten. Held for the shared forms (create and edit,
delete) and for the water history, whose payloads are written by hand."""
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from django.utils import timezone

from farm.forms.site import SiteForm
from farm.resources.site import SiteResource
from farm.tests.test_water import WaterTestCase
from farm.water.views import history_data, window_props

from .formpayload import delete_payload, form_payload
from .softdelete import plan_delete


def unread(sent, *files):
    """The keys of `sent` no island file reads: neither as `.key` nor taken out of its props by name."""
    text = '\n'.join((Path(settings.BASE_DIR) / 'frontend' / 'islands' / name).read_text(encoding='utf-8') for name in files)
    text = re.sub(r'/\*.*?\*/|(?<![:\'"])//[^\n]*', '', text, flags=re.DOTALL)
    named = ' '.join(re.findall(r'\{([^{}]*)\}: \w*Props\)', text))
    return sorted(key for key in sent if not re.search(rf'(?<!\.)\.{key}\b', text) and not re.search(rf'\b{key}\b', named))


class IslandKeysTests(WaterTestCase):
    def test_a_form_and_a_delete_confirmation_send_only_what_the_page_reads(self):
        self.assertEqual(unread(form_payload(SiteForm(), action='/'), 'pages/RecordForm.tsx'), [])
        sent = delete_payload(self.bergen, plan_delete(self.bergen), SiteResource.name, action='/delete/', cancel='/')
        self.assertEqual(unread(sent, 'pages/ConfirmDelete.tsx'), [])

    def test_the_water_history_sends_only_what_the_page_reads(self):
        request = RequestFactory().get('/', {'range': '7d'})
        request.user = get_user_model().objects.create_superuser('keys', 'keys@example.com', 'x')
        request.LANGUAGE_CODE = 'en'
        data = history_data(request, self.t1)
        props = {**data, **window_props(request, data, '/', timezone.get_default_timezone())}
        # `range` is the JSON answer's own (?view=history): which window was asked for; the page marks its link instead
        self.assertEqual(unread(props, 'water.tsx'), ['range'])
        self.assertEqual(unread(props['words'], 'water.tsx', 'lib/series.ts'), [])
