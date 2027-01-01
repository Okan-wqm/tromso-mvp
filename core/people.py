"""People as the pages name and offer them: one rule for the tasks' assignees, the team of an experiment and the
messages' members."""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils.translation import gettext, gettext_lazy as _

from .find import fold, folded

# REVIEW-12b M1 (12b-G1, a go-live gate: before the first real account): every activity-log row keeps the username of
# who wrote it for good (`user_name`, docs/erasure.md), and every History tab, the activity log and the knowledge pages
# print it to colleagues, so a username that is an e-mail address could never be erased from them. A username is a
# handle; it never holds "@".
ADDRESS_USERNAME = _('A username cannot be an e-mail address: it is shown on every record the person saves and kept '
                     'in the activity log for good. Use a name such as kari.nordmann, without @.')


def username_problem(username):
    """Why `username` cannot be an account's username ('' when it can): THE rule, said by the Users form on its field
    and held for every way an account is made or renamed by `refuse_address_username`; `manage.py check --database
    default` counts the accounts named so before it (core.W007)."""
    return str(ADDRESS_USERNAME) if '@' in (username or '') else ''


def refuse_address_username(sender, instance, update_fields=None, raw=False, **kwargs):
    """pre_save of the user model (core.apps): no account is made, or renamed, with a username that is an address,
    whatever makes it: the Users form (which says it on its field first), `createsuperuser` (the platform admin,
    docs/ops/first-admin.md: it stops with the sentence), a script. An account named so before the rule is saved as it
    is (its sign-in, its roles) until a person renames it: core.W007 counts them. A queryset's update() is not a save."""
    username = instance.get_username()
    if raw or not username_problem(username):
        return
    if not instance._state.adding:
        if update_fields is not None and sender.USERNAME_FIELD not in update_fields:
            return
        stored = sender._default_manager.filter(pk=instance.pk).values_list(sender.USERNAME_FIELD, flat=True).first()
        if stored == username:
            return
    raise ValidationError({sender.USERNAME_FIELD: username_problem(username)})


SAME_NAME = _('%(name)s is this name already: capital and small letters make no other name.')


def same_name(model, field, value, but=None):
    """The record of `model` whose `field` is `value` but for its letters (core.find.fold), other than `but` (an id): a second
    account Test.Lead beside test.lead, a second role VET beside Vet (1-G10). None when there is none. The database holds
    it for every way one is made (core 0032's unique indexes)."""
    return (model._default_manager.annotate(name_folded=folded(field)).filter(name_folded=fold(value)).exclude(pk=but)
            .order_by('pk').first())


def refuse_same_name(form, field, value):
    """In a form's clean_<field>: refuses a name another record has with other letters, and names that one. The very same
    name is left to Django's own unique check, which has its own sentence."""
    same = same_name(form._meta.model, field, value, but=form.instance.pk)
    if same is not None and getattr(same, field) != value:
        raise ValidationError(SAME_NAME % {'name': getattr(same, field)})


def person_name(user):
    """A person as the pages name them: their full name, else their username."""
    return user.get_full_name() or user.get_username()


def recorder(user):
    """Who wrote or voided a record, as its row names them: their username, as the activity log keeps it; a record no person
    wrote (the demo's, a worker's) is the system's, in the reader's language. In a template: `{{ record.created_by|recorder }}`."""
    return user.get_username() if user else gettext('system')


def who_can(app_label, codename):
    """The people something can be for: active users who hold a permission (the platform admin among them), by
    name. Someone who cannot read a page could never see what was given to them."""
    users = get_user_model().objects
    perm = Permission.objects.filter(content_type__app_label=app_label, codename=codename)
    holders = (Q(is_superuser=True) | Q(pk__in=users.filter(groups__permissions__in=perm).values('pk'))
               | Q(pk__in=users.filter(user_permissions__in=perm).values('pk')))
    return users.filter(holders, is_active=True).order_by('first_name', 'last_name', 'username')
