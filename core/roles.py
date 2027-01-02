"""The ready roles: starting points for Company › Administration › Roles as data. There are no built-in roles: nothing here is
made on migrate, put on a person, or written over a role that exists. An app keeps its own as `Preset`s (hr/roles.py,
experiments/roles.py), the company's are in config/roles.py, which lists them all (settings.READY_ROLES).

Two ways to make one, both by the platform admin: `/roles/ready/` says each in words and opens the new-role form filled in
with it (RoleResource.form; what is saved is the form's, by the tab's own create), and a command makes them as they are
(`manage.py ready_roles`), through `create` here. Every right is one the role matrix offers
(core.access), so an administrator reads and changes each one there."""
from dataclasses import dataclass

from django.conf import settings
from django.contrib.auth.models import Group, Permission
from django.db import transaction
from django.utils import translation
from django.utils.module_loading import import_string
from django.utils.text import slugify
from django.utils.translation import gettext

from . import access
from .find import fold


@dataclass(frozen=True)
class Preset:
    name: str                # its English name, marked with gettext_noop: a role is named in one language
    permissions: tuple       # 'app.codename', as user.has_perm spells them
    can: str = ''            # what its holder does, in a sentence for the platform admin
    cannot: str = ''         # what it leaves out that its name could promise

    @property
    def key(self):
        """'fish-health': how an address and a command name it, the same in every language."""
        return slugify(self.name)

    def name_in(self, language):
        with translation.override(language):
            return gettext(self.name)

    @property
    def allows(self):
        """Its rights as the list of roles says a role's: 'Sites: read; Tasks: read, create'."""
        return access.summary_of(self.permissions)


def ready():
    """Every ready role, in the order they are offered."""
    return import_string(settings.READY_ROLES)


def ready_role(key):
    return next((preset for preset in ready() if preset.key == key), None)


def taken(presets=None):
    """{key: the role that has a ready role's name already, in any of the platform's languages and however it is written}: the
    one answer for the page and for `create`, so a role there is in Norwegian is not made again in English."""
    there = {fold(group.name): group for group in Group.objects.order_by('-pk')}
    named = {preset.key: [fold(preset.name_in(code)) for code, _label in settings.LANGUAGES]
             for preset in (ready() if presets is None else presets)}
    return {key: there[name] for key, names in named.items() for name in names if name in there}


def missing(preset, role):
    """The rights of a ready role that `role` does not have, in the ready role's order."""
    held = {access.perm_name(permission) for permission in role.permissions.select_related('content_type')}
    return [right for right in preset.permissions if right not in held]


def more(preset, role):
    """`missing` in words, as the list of roles says a role's rights ('' without a role, or when it has them all)."""
    return access.summary_of(missing(preset, role)) if role is not None else ''


def left_out():
    """The areas no ready role opens (config.roles.LEFT_OUT), by the names the matrix gives them: said where the ready roles
    are chosen, so nobody takes a missing right for a granted one."""
    models = import_string(settings.READY_ROLES_LEFT_OUT)
    return [area for area in access.areas() if area.model in models]


def permission(name):
    app, codename = name.split('.')
    return Permission.objects.get(content_type__app_label=app, codename=codename)


def create(presets, language='en'):
    """Makes each of `presets`, named in `language`, when no role has its name (`taken`: in any language), each logged as the
    roles tab logs a new role: its name and its permissions as the matrix reads them, by the system (an operator's command;
    the data-layering audit, L-3). A role that exists is left as it is, whatever was changed in it. Returns
    [(name, created)], the name of the role there is when it was there."""
    from . import audit
    from .resources import RoleResource
    done = []
    with transaction.atomic():
        there = taken(presets)
        for preset in presets:
            created = preset.key not in there
            name = preset.name_in(language) if created else there[preset.key].name
            if created:
                group = Group.objects.create(name=name)
                group.permissions.set([permission(right) for right in preset.permissions])
                with audit.source_language():
                    audit.record_create(None, group, RoleResource.recorded(group), entity_type=RoleResource.entity_type())
            done.append((name, created))
    return done
