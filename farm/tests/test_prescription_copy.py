"""The copy of a prescription kept with its treatment (the law review's L6 of 02.01.2027: no file could be attached anywhere)."""
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, transaction
from django.test import override_settings
from django.urls import reverse

from core.island_props import props_of
from core.models import AuditLog

from ..health import services
from ..models import PrescriptionCopy
from .helpers import role
from .test_health import HealthTestCase

PDF = b'%PDF-1.4\nprescription\n'
JPG = b'\xff\xd8\xff\xe0photo of the paper'


class PrescriptionCopyTests(HealthTestCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        self.enterContext(override_settings(MEDIA_ROOT=folder))
        self.client.force_login(self.user)
        self.bath = self.medicine(days=7)
        self.treatment = self.treat(self.bath, 3, 3)

    def send(self, data=PDF, name='recept.pdf', treatment=None):
        return self.client.post(reverse('farm:treatment_copy', args=[(treatment or self.treatment).pk]),
                                {'file': SimpleUploadedFile(name, data)})

    def read(self, copy):
        return self.client.get(reverse('farm:prescription_file', args=[copy.pk]))

    def test_a_pdf_and_a_photo_are_kept_listed_and_opened(self):
        self.assertEqual(self.send().status_code, 302)
        self.assertEqual(self.send(JPG, 'photo.jpeg').status_code, 302)
        pdf, photo = PrescriptionCopy.objects.all()
        for copy, data, kind in ((pdf, PDF, 'application/pdf'), (photo, JPG, 'image/jpeg')):
            opened = self.read(copy)
            self.assertEqual((b''.join(opened.streaming_content), opened['Content-Type']), (data, kind))
            self.assertIn(copy.file_name, opened['Content-Disposition'])
            self.assertNotIn(copy.file_name, copy.file.name)                # a name of our own in the store
        page = self.client.get(reverse('farm:treatments'), {'ui': 'next'}).content.decode()
        [row] = props_of(page, 'list-page')['table']['rows']
        self.assertEqual([each['label'] for each in row['actions'] if 'prescriptions/' in each['href']], ['recept.pdf', 'photo.jpeg'])
        self.assertContains(self.client.get(reverse('farm:treatments'), {'ui': 'classic'}), 'recept.pdf')
        self.assertTrue(AuditLog.objects.filter(entity_id=str(self.treatment.pk), changes__icontains='recept.pdf').exists())

    def test_what_it_is_is_read_from_the_file_not_from_its_name(self):
        refused = self.send(b'<html><script>alert(1)</script>', 'recept.pdf')
        self.assertEqual(refused.status_code, 422)
        self.assertIn('not a PDF, a JPG or a PNG', str(refused.context['form'].errors['file']))
        with override_settings(KNOWLEDGE_MAX_FILE_BYTES=5):
            self.assertIn('is taken', str(self.send().context['form'].errors['file']))
        self.assertFalse(PrescriptionCopy.objects.exists())

    def test_the_same_file_twice_is_one_copy_and_none_is_changed_or_deleted(self):
        self.send()
        self.send(name='again.pdf')
        copy = PrescriptionCopy.objects.get()
        for write in (lambda: PrescriptionCopy.objects.filter(pk=copy.pk).update(file_name='x'),
                      lambda: PrescriptionCopy.objects.filter(pk=copy.pk).delete()):
            with self.assertRaises(DatabaseError), transaction.atomic():
                write()

    def test_it_stays_with_a_voided_treatment_and_goes_with_the_one_in_its_place(self):
        self.send()
        again = self.going_on(self.treat, self.bath, 4, 4, replaces=self.treatment, void_reason='another day')
        first, carried = PrescriptionCopy.objects.all()
        self.assertEqual((carried.treatment, carried.file.name), (again, first.file.name))
        self.assertEqual(self.read(first).status_code, 200)
        self.going_on(services.void_treatment, self.user, again, 'never given')
        self.assertEqual(self.read(carried).status_code, 200)
        self.assertEqual(self.send(treatment=again).status_code, 404)

    def test_who_reads_treatments_opens_it_and_who_edits_them_adds_it(self):
        self.send()
        copy = PrescriptionCopy.objects.get()
        self.user.groups.clear()
        self.user.groups.add(role('Reader', 'view_treatment'))
        self.assertEqual((self.read(copy).status_code, self.send(JPG).status_code), (200, 403))
        self.user.groups.clear()
        self.assertEqual(self.read(copy).status_code, 403)
        self.client.logout()
        self.assertEqual(self.read(copy).status_code, 302)

    def test_a_treatment_without_a_medicine_has_none(self):
        thermal = self.treat(None, 2, 2, method='thermal', notes='Thermolicer')
        self.assertEqual(self.send(treatment=thermal).status_code, 404)
