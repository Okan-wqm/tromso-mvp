"""LAW-1 step 2: the authority's loss categories and the category each cause recorded here is reported under: reference data
a person edits, seeded only where the official page itself names the case, the rest "not placed"."""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import AuditLog
from core.testing import delete_confirmed
from farm.models.harvest import SLAUGHTER_REJECT
from farm.models.stock import PRODUCTION_CULL_REASONS, AdjustmentReason, MortalityCause
from farm.tests.helpers import role

from ..models import CAUSE_LISTS, LossCategory, LossPlacement

PERMISSIONS = ('view_losscategory', 'add_losscategory', 'change_losscategory', 'delete_losscategory', 'view_lossplacement',
               'change_lossplacement', 'view_auditlog')


class SeedTests(TestCase):
    def test_the_thirteen_categories_of_the_official_page_without_a_code(self):
        found = LossCategory.objects.all()
        self.assertEqual(sorted(str(category) for category in found), sorted([
            'Dødelighet: Infeksjonssykdommer', 'Dødelighet: Miljøforhold', 'Dødelighet: Skader og traumer',
            'Dødelighet: Fysiologiske årsaker', 'Dødelighet: Andre årsaker', 'Avliving: Infeksjonssykdommer',
            'Avliving: Smitteforebygging', 'Avliving: Miljøforhold', 'Avliving: Skader og traumer',
            'Avliving: Fysiologiske årsaker', 'Avliving: Andre årsaker', 'Rømming', 'Utkast slakteri']))
        self.assertEqual({category.official_code for category in found}, {''})          # the list needs a login: none invented
        self.assertTrue(all(category.words for category in found))

    def test_every_cause_a_person_can_record_of_a_production_fish_has_a_row(self):
        asked = {('mortality', cause.value) for cause in MortalityCause}
        asked |= {('cull', reason.value) for reason in PRODUCTION_CULL_REASONS}
        asked |= {('harvest', SLAUGHTER_REJECT)} | {('adjustment', reason.value) for reason in AdjustmentReason}
        rows = LossPlacement.objects.all()
        self.assertEqual({(row.kind, row.cause) for row in rows}, asked)
        self.assertEqual(len(rows), len(asked))
        for row in rows:
            row.full_clean()
            self.assertIn(row.cause, CAUSE_LISTS[row.kind].values)

    def test_a_cause_is_placed_only_with_the_pages_words_for_it(self):
        placed = {f'{row.kind} {row.cause}': str(row.category) for row in LossPlacement.objects.exclude(category=None)}
        self.assertEqual(placed, {
            'mortality infection': 'Dødelighet: Infeksjonssykdommer',
            'mortality water_quality': 'Dødelighet: Miljøforhold', 'mortality oxygen': 'Dødelighet: Miljøforhold',
            'mortality temperature': 'Dødelighet: Miljøforhold', 'mortality ammonia': 'Dødelighet: Miljøforhold',
            'mortality poisoning': 'Dødelighet: Miljøforhold',
            'mortality handling': 'Dødelighet: Skader og traumer', 'mortality predation': 'Dødelighet: Skader og traumer',
            'mortality treatment': 'Dødelighet: Skader og traumer', 'mortality injury': 'Dødelighet: Skader og traumer',
            'mortality egg_fry': 'Dødelighet: Fysiologiske årsaker',
            'mortality smoltification': 'Dødelighet: Fysiologiske årsaker',
            'mortality failed_adaptation': 'Dødelighet: Fysiologiske årsaker',
            'mortality deficiency': 'Dødelighet: Andre årsaker', 'mortality tumour': 'Dødelighet: Andre årsaker',
            'cull infection': 'Avliving: Infeksjonssykdommer', 'cull infection_control': 'Avliving: Smitteforebygging',
            'cull environment': 'Avliving: Miljøforhold', 'cull injured': 'Avliving: Skader og traumer',
            'cull treatment_harm': 'Avliving: Skader og traumer',
            'cull smoltification': 'Avliving: Fysiologiske årsaker',
            'cull failed_adaptation': 'Avliving: Fysiologiske årsaker', 'cull deficiency': 'Avliving: Andre årsaker',
            'cull tumour': 'Avliving: Andre årsaker', 'cull sampling': 'Avliving: Andre årsaker',
            'harvest slaughter_reject': 'Utkast slakteri', 'adjustment escape': 'Rømming'})
        self.assertFalse(LossPlacement.objects.exclude(category=None).filter(basis='').exists())
        for cause in ('unknown', 'stress', 'disease', 'other'):              # the page does not say where these go
            self.assertIsNone(LossPlacement.objects.get(kind='mortality', cause=cause).category)


class PageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user('kari', 'kari@example.com', 'x')
        cls.user.groups.add(role('Reports', *PERMISSIONS))

    def setUp(self):
        self.client.force_login(self.user)

    def test_a_cause_is_placed_through_its_page_and_only_under_its_own_kind_of_loss(self):
        row = LossPlacement.objects.get(kind='mortality', cause='stress')
        url = reverse('reports:lossplacement_edit', args=[row.pk])
        choices = self.client.get(url).context['form'].fields['category'].queryset
        self.assertEqual({category.kind for category in choices}, {'mortality'})
        wrong = LossCategory.objects.get(kind='cull', name='Miljøforhold')
        refused = self.client.post(url, {'category': str(wrong.pk), 'basis': 'x', 'version': row.version})
        self.assertIn('category', refused.context['form'].errors)
        right = LossCategory.objects.get(kind='mortality', name='Andre årsaker')
        self.client.post(url, {'category': str(right.pk), 'basis': 'Their mail of 04.01.2027', 'version': row.version})
        row.refresh_from_db()
        self.assertEqual((row.category, row.basis, row.updated_by), (right, 'Their mail of 04.01.2027', self.user))
        logged = AuditLog.objects.get(entity_id=str(row.pk))
        self.assertEqual((logged.entity_type, logged.entity_label), ('cause of loss', 'Died: Stress'))
        self.assertEqual(logged.changes['The authority’s category'], [None, 'Dødelighet: Andre årsaker'])

    def test_the_lists_say_what_is_not_placed_in_both_looks(self):
        for look in ('classic', 'next'):
            page = self.client.get(reverse('reports:lossplacement_list'), {'ui': look}).content.decode()
            for text in ('Not placed', 'Avliving: Smitteforebygging', 'Egg or fry mortality'):
                self.assertIn(text, page)
            left = self.client.get(reverse('reports:lossplacement_list'), {'ui': look, 'placed': 'no'}).content.decode()
            self.assertIn('Cannibalism', left)
            self.assertNotIn('Egg or fry mortality', left)
            page = self.client.get(reverse('reports:losscategory_list'), {'ui': look}).content.decode()
            for text in ('No code yet', 'Utkast slakteri', 'Died: Low oxygen'):
                self.assertIn(text, page)
        # one row per cause: none is made, none is taken away
        listed = reverse('reports:lossplacement_list')
        self.assertEqual(self.client.get(f'{listed}new/').status_code, 404)
        self.assertEqual(self.client.post(f'{listed}{LossPlacement.objects.first().pk}/delete/').status_code, 404)

    def test_a_category_is_made_given_its_code_and_deleted_only_when_no_cause_goes_to_it(self):
        data = {'kind': 'mortality', 'name': 'Uavklart', 'words': '', 'official_code': ''}
        self.client.post(reverse('reports:losscategory_create'), data)
        made = LossCategory.objects.get(name='Uavklart')
        edit = reverse('reports:losscategory_edit', args=[made.pk])
        self.client.post(edit, {**data, 'official_code': 'D9', 'version': made.version})
        made.refresh_from_db()
        self.assertEqual(made.official_code, 'D9')
        row = LossPlacement.objects.get(kind='mortality', cause='unknown')
        LossPlacement.objects.filter(pk=row.pk).update(category=made)
        moved = self.client.post(edit, {**data, 'kind': 'cull', 'version': made.version})
        self.assertIn('Died: Unknown', moved.context['form'].errors['kind'][0])
        self.client.post(reverse('reports:losscategory_delete', args=[made.pk]), {'confirm': '1'})
        self.assertFalse(LossCategory.all_objects.get(pk=made.pk).is_deleted)                   # a cause is reported under it
        LossPlacement.objects.filter(pk=row.pk).update(category=None)
        delete_confirmed(self.client, reverse('reports:losscategory_delete', args=[made.pk]))
        self.assertTrue(LossCategory.all_objects.get(pk=made.pk).is_deleted)
        with self.subTest('twice the same name'):
            again = self.client.post(reverse('reports:losscategory_create'), {**data, 'name': 'Miljøforhold'})
            self.assertIn('This kind of loss has a category of this name already.', str(again.context['form'].errors))
            self.assertEqual(LossCategory.objects.filter(kind='mortality', name='Miljøforhold').count(), 1)

    def test_without_the_right_nothing_is_read_or_changed(self):
        other = get_user_model().objects.create_user('ola', 'ola@example.com', 'x')
        other.groups.add(role('Other', 'view_report'))
        self.client.force_login(other)
        row = LossPlacement.objects.first()
        for url in (reverse('reports:lossplacement_list'), reverse('reports:losscategory_list'),
                    reverse('reports:lossplacement_edit', args=[row.pk])):
            self.assertEqual(self.client.get(url).status_code, 403)
