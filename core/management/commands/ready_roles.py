from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import translation

from ... import roles


class Command(BaseCommand):
    help = ('The ready roles (config.roles): without a name lists them, in words; with names creates those, as they are, when no '
            'role has their name. A role that exists is kept as it is, and none is given to anybody.')

    def add_arguments(self, parser):
        parser.add_argument('role', nargs='*', help='Which to create: fish-health store-keeper (as the list names them).')
        parser.add_argument('--language', default='en', help='The language of the roles\' names (en, nb or tr).')

    def handle(self, *args, **options):
        if options['language'] not in dict(settings.LANGUAGES):
            raise CommandError(f'No such language: {options["language"]}.')
        chosen = [roles.ready_role(key) for key in options['role']]
        if None in chosen:
            raise CommandError(f'No such ready role: {options["role"][chosen.index(None)]}. '
                               f'There are {", ".join(preset.key for preset in roles.ready())}.')
        if not chosen:
            with translation.override(options['language']):
                for preset in roles.ready():
                    self.stdout.write(f'{preset.key} ({preset.name_in(options["language"])})\n  {preset.can}\n  {preset.cannot}')
            return
        for name, created in roles.create(chosen, options['language']):
            self.stdout.write(f'{name}: created.' if created else f'{name}: exists, kept as it is.')
