"""Every named route is led to by the product: a template, a script or a module of it names the route, outside the view
that answers it. A route nothing names is a page nobody can open from the program: a chart of a place, the trail and the
replay of a unit's water, the Charts page's data and a system's Deffeyes window answered at their addresses for months,
were kept, translated and tested, and no page led to any of them (audit DOC-B2, 1.1.2027). Link such a route from the
page where it belongs, or remove it with its view and template.

Named: in quotes ('farm:water'), or composed (f'farm:stock_{kind}', f'inventory:{name}' beside the words themselves, an
HR route under its Production mount, core.crud.mounted_name). A tab's own routes are its Resource's: the list page, its
dialogs and its row lists link each other (core/crud.py), and the menu has every list (config/tests)."""
import ast
import re
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import URLResolver, get_resolver

from .crud import Resource
from .modules import is_test_module

ROOT = Path(settings.BASE_DIR)
SKIPPED = {'node_modules', 'migrations', 'chemcore', 'sensors-ingest', 'static', 'staticfiles', 'docs', 'locale', 'test'}
NAME = re.compile(r"""['"]((?:[a-z]+:)?[a-z][a-z0-9_]*)(?=['"?])""")
COMPOSED = re.compile(r"""f(['"])([a-z]+):((?:[a-z0-9_]|\{[^{}]*\})*\{[^{}]*\}(?:[a-z0-9_]|\{[^{}]*\})*)\1""")

# The routes the product leads to without their name, each with what does.
ELSEWHERE = {
    'password_change_done': "Django's PasswordChangeView sends there once the password is changed (its success_url)",
    'password_reset_done': "Django's PasswordResetView, once the link is asked for",
    'password_reset_complete': "Django's PasswordResetConfirmView, once the new password is set",
}


def named_routes(patterns=None, namespace=''):
    """{name: the function or class that answers} of every named route outside Django's admin."""
    found = {}
    for item in get_resolver().url_patterns if patterns is None else patterns:
        if isinstance(item, URLResolver):
            if item.namespace != 'admin':
                found |= named_routes(item.url_patterns, f'{item.namespace}:' if item.namespace else namespace)
        elif item.name:
            view = item.callback
            while hasattr(view, '__wrapped__'):
                view = view.__wrapped__
            found[namespace + item.name] = getattr(view, 'view_class', view)
    return found


@lru_cache(maxsize=1)
def sources():
    """{file: its text} of the product: templates, scripts of the browser, modules that are neither tests nor the lists of
    routes themselves (urls.py)."""
    found = {}
    for pattern in ('templates/**/*.html', 'frontend/**/*.ts', 'frontend/**/*.tsx', '*/**/*.py'):
        for path in ROOT.glob(pattern):
            inside = path.relative_to(ROOT)
            if inside.parts[0].startswith('.') or SKIPPED & set(inside.parts) or inside.name == 'urls.py' or is_test_module(inside):
                continue
            found[inside.as_posix()] = path.read_text(encoding='utf-8')
    return found


def own_lines(view):
    """(file, first line, last line) of a view of the project; None of a library's."""
    file = sources().get(f"{view.__module__.replace('.', '/')}.py")
    if file is None:
        return None
    for node in ast.parse(file).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name == view.__name__:
            return f"{view.__module__.replace('.', '/')}.py", min([node.lineno, *(each.lineno for each in node.decorator_list)]), node.end_lineno
    return None


def unnamed(routes, texts):
    """The names of `routes` that nothing in `texts` names outside the view that answers."""
    said, composed = {}, []
    for file, text in texts.items():
        for match in NAME.finditer(text):
            said.setdefault(match[1], []).append((file, text.count('\n', 0, match.start()) + 1))
        for match in COMPOSED.finditer(text):
            rule = re.sub(r'\{[^{}]*\}', '\0', match[3])
            composed.append((file, match[2], rule.strip('\0') != '', re.compile(re.escape(rule).replace('\0', '[a-z0-9_]+'))))
    mounts = {mount.key for tab in Resource.registry for mount in tab.mounts}

    def is_named(name, view):
        own = own_lines(view)
        for file, line in said.get(name, ()):
            if own is None or file != own[0] or not own[1] <= line <= own[2]:
                return True
        namespace, _colon, short = name.rpartition(':')
        # a name made only of a word ({name}) leads to the words its own file says
        return any(namespace == space and rule.fullmatch(short) and (literal or any(file == each for each, _line in said.get(short, ())))
                   for file, space, literal, rule in composed)

    missing = []
    for name, view in routes.items():
        namespace, _colon, short = name.rpartition(':')
        plain = next((f'{namespace}:{short.removeprefix(f"{key}_")}' for key in mounts if short.startswith(f'{key}_')), name)
        if not is_named(name, view) and not (plain in routes and is_named(plain, view)):
            missing.append(name)
    return sorted(missing)


class RoutesNamedTests(SimpleTestCase):
    def test_every_route_is_led_to_by_the_product(self):
        # a tab's list, dialogs, page and row lists are answered by core/crud.py itself (ResourceView.as_view)
        routes = {name: view for name, view in named_routes().items() if view.__module__ != 'core.crud'}
        self.assertGreater(len(routes), 100)
        self.assertEqual(unnamed(routes, sources()), sorted(ELSEWHERE),
                         'No template, script or module names these routes outside their own view: link each from the '
                         'page where it belongs, or remove it.')

    def test_the_finder_finds_one(self):
        """Not vacuous: a route named nowhere, only in its own view, and in a comment without quotes."""
        routes = named_routes()
        view = routes['farm:water']
        file, first, _last = own_lines(view)
        texts = {name: '' for name in sources()}
        texts[file] = '\n' * first + "    here = reverse('farm:water')\n"
        self.assertEqual(unnamed({'farm:water': view}, texts), ['farm:water'])
        texts['templates/a.html'] = '{# farm:water is the page #}'
        self.assertEqual(unnamed({'farm:water': view}, texts), ['farm:water'])
        texts['templates/a.html'] = "{% url 'farm:water' %}"
        self.assertEqual(unnamed({'farm:water': view}, texts), [])
