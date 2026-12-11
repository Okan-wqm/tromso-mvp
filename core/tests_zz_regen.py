"""TEMPORARY, on a ci/ ref only (never on the branch): renders what core/tests_layout_pages.py and
core/tests_fixtures_fresh.py compare (the layout parts and the test world's recorded fixtures) and leaves them under
.build/island-props/regen, which the shard's artifact uploads, so they are recorded on CI and not on the PC."""
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import translation

from core import layout_pages, recorded_fixtures

OUT = Path(settings.BASE_DIR) / '.build' / 'island-props' / 'regen'


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'],
                   ISLANDS_MANIFEST=str(Path(settings.BASE_DIR) / 'core' / 'testdata' / 'islands-company-manifest.json'))
class RegenTests(TestCase):
    def test_render_and_leave_them_for_the_artifact(self):
        for name, text in layout_pages.rendered().items():
            path = OUT / 'layout' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8', newline='\n')
        from core.test_world import MOMENT, ticking, world
        with translation.override('en'):
            with mock.patch('django.utils.timezone.now', side_effect=ticking()):
                admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
                world(admin)
            with mock.patch('django.utils.timezone.now', return_value=MOMENT):
                texts, _missing = recorded_fixtures.render_all(admin)
        for name, text in texts.items():
            path = OUT / 'pages' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8', newline='\n')
        self.assertTrue(texts)
