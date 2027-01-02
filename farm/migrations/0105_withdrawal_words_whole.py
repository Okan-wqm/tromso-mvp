"""The words of a withdrawal somebody went on past are kept whole: what the prescription says, the product's text and how the one was
compared with the other are longer than 500 characters together. No row is rewritten (varchar to text)."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0104_prescription_copies'),
    ]

    operations = [
        migrations.AlterField(
            model_name='handlingacknowledgement',
            name='withdrawal_reason',
            field=models.TextField(blank=True, verbose_name='Withdrawal'),
        ),
        migrations.AlterField(
            model_name='withdrawalacknowledgement',
            name='reason',
            field=models.TextField(blank=True, verbose_name='Withdrawal'),
        ),
    ]
