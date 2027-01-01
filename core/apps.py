from django.apps import AppConfig
from django.core.signals import request_finished


class CoreConfig(AppConfig):
    name = 'core'

    def ready(self):
        from django.conf import settings

        # How every app's records are sealed, before anything is imported that reads one.
        from . import sealing
        sealing.declare_every_app()

        from . import checks, dates, numbers  # noqa: F401  checks registers the system checks
        from .language import end_request_language
        request_finished.connect(end_request_language, dispatch_uid='core.language.end_request_language')
        # A sign-in starts the session's own clock (7-G9: core.middleware.SessionTimeMiddleware).
        from django.contrib.auth.signals import user_logged_in

        from .middleware import signed_in
        user_logged_in.connect(signed_in, dispatch_uid='core.middleware.signed_in')
        # No account is made or renamed with a username that is an address (REVIEW-12b M1, 12b-G1: the log keeps it).
        from django.contrib.auth import get_user_model
        from django.db.models.signals import pre_save

        from .people import refuse_address_username
        pre_save.connect(refuse_address_username, sender=get_user_model(),
                         dispatch_uid='core.people.refuse_address_username')
        # Every form's date and moment, a model form's too: the shared box typed dd.mm.yyyy [HH:MM] (owner rule), never the
        # browser's own; the shape said in an error, one window of dates, a moment's time required (core/dates.py).
        dates.install()
        # And every form's number: typed as the page's language writes it, its own thousands taken, what reads two ways
        # refused in words, never guessed (core/numbers.py).
        numbers.install()
        # And every table's records have a name in the reader's language, Django's own link tables too (core/database.py).
        from .database import name_models
        name_models()
        # And every select with nothing chosen, whoever built the field, says the same word.
        from django.db.models import fields

        from .widgets import CHOOSE
        fields.BLANK_CHOICE_LABEL = CHOOSE
        # The rows about another record (by its entity type and id) are hidden with it (core.sealing ABOUT).
        from . import audit
        # What the log says about the accounts and the roles (addresses, who holds what, where a link went) is for who
        # manages them, the platform admin (0-G12), under every name their rows have (audit.entity_types: a role's are 'role').
        for entity_type, perm in (('user', 'auth.view_user'), ('role', 'auth.view_group'), ('group', 'auth.view_group')):
            audit.restrict(entity_type, perm)
        from .models import AccessEvent, AuditLog, DetachedLink, EntryKey
        for model in (AuditLog, AccessEvent, EntryKey, DetachedLink):
            sealing.declare(model, mode=sealing.ABOUT, rows=audit.sealed_out)
        # And an entry about a record taken out of a place is hidden with the place it was in.
        audit.watch_places()
        # The versions of a kept row are hidden with it, and with any version of it the viewer may not see (core.versions).
        from . import versions
        from .models import RowVersion
        sealing.declare(RowVersion, mode=sealing.ABOUT, rows=versions.sealed_out)
        # The new look's dialog builders of every app (an app's `dialogs` module registers them, core/dialogs.py): found
        # here, so a view's dialog never depends on whether that module was imported before.
        from django.utils.module_loading import autodiscover_modules
        autodiscover_modules('dialogs')
        if settings.CLOCK_GUARD:            # the tests: |date and |time refuse an aware moment without a clock filter
            from . import clock_guard
            clock_guard.install()
