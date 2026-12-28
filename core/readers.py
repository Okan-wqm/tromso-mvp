"""Who reads each column of the project's tables, and where a person sees it, read from the code in one pass (the data
map's "Read by" and "Shown at": core.datamap; core.test_datamap requires every column to have a reader and a page, or to
say why not). A column nobody reads is a question somebody answers for nothing, or a rule the farm believes in and nothing
follows (a system's largest biomass was typed and never compared with its fish).

A reader is a file of the project that takes the value: Python (an attribute that is read, a name handed to a query or to
getattr, the keyword of a filter, a column in SQL text), a template (a variable's part), or the ingest's SQL. It is not:
the model's own line of the field and its constraints, a form (it writes the column), screens.py and the admin, a
migration, a test, a command that fills test data, and the lists of what the activity log compares: a column that is only
kept is read by nobody.

A name one table alone has proves its reader. A name several tables share (`notes`, `status`, `name`) proves nothing by
itself: it counts only when the file names the table too (its model, its tab, its table in SQL) or reads it off something
called so (`batch.notes`, `row.feed.notes`)."""
import ast
import re
from collections import Counter, defaultdict
from functools import cache
from pathlib import Path

from django.conf import settings
from django.db import models

from .audit import english
from .modules import is_test_module

ROOT = Path(settings.BASE_DIR)
# The calls whose text arguments name columns.
NAMING = {'values', 'values_list', 'only', 'order_by', 'F', 'OuterRef', 'Sum', 'Min', 'Max', 'Avg', 'Count', 'Coalesce',
          'Cast', 'ArrayAgg', 'StringAgg', 'getattr', 'attrgetter', 'itemgetter', 'select_related', 'prefetch_related', 'Prefetch',
          'distinct', 'matching', 'get_FOO_display', 'latest', 'earliest', 'aggregate', 'dates', 'datetimes', 'pop'}
# The calls whose keywords name columns that are compared with something.
COMPARING = {'filter', 'exclude', 'get', 'Q', 'When', 'get_or_create', 'update_or_create', 'get_object_or_404', 'alive'}
# A list with one of these words in its name says what is kept or drawn on a form, not what is read.
KEPT = re.compile(r'LOGGED|PRIVATE|FIELDS$|CARRIED|private_fields|localized_fields|_FORM_TABS|^tabs$|^fields$|^CLEAR$')
# The calls that write or log a record: what they are given is kept, not read.
WRITING = {'snapshot', 'save', 'bulk_create', 'bulk_update', 'create'}
# What a model does to check and save itself.
CHECKING = re.compile(r'^(full_)?clean|^save|_?checks?($|_)|constraints|^_?validate|^__(?!str__)')
SQL = re.compile(r'\b(SELECT|UPDATE|INSERT INTO|DELETE FROM|JOIN|WHERE)\b')
LOOKUPS = {'exact', 'iexact', 'in', 'gt', 'gte', 'lt', 'lte', 'range', 'isnull', 'contains', 'icontains', 'startswith',
           'istartswith', 'overlap', 'date', 'year', 'month', 'has_key', 'has_any_keys'}
# Python that fills, checks or keeps, and draws nothing: a reader there is no page.
NO_PAGE = re.compile(r'(^|/)(models?|services|management|checks|signals|apps|urls|schema|locks|sources|worker|demo|seed\w*)(/|\.py$)')


def _left_out(path):
    """Files whose naming a column is no reading of it."""
    parts = path.parts
    return ('migrations' in parts or 'forms' in parts or parts[-1] in ('forms.py', 'screens.py', 'admin.py', 'readers.py')
            or is_test_module(path) or parts[-1].startswith(('demo', 'seed')))


class Reading:
    """What one file reads: `names` {name: the receivers it is read off ('' for none)}, `said`: every word that can name
    a table (identifiers, the table names in its SQL); `quoted`: names it holds as text for a call to come, which prove a
    reader only of a name one table alone has."""

    def __init__(self):
        self.names, self.said, self.quoted = defaultdict(set), set(), set()

    def add(self, path, receiver=''):
        """A name, or a path of names over links ('batch__notes', '-date'): each part is read, off the one before."""
        for part in re.split(r'__|\.', path.lstrip('-+')):
            if part in LOOKUPS and receiver:
                continue
            self.names[part].add(receiver)
            receiver = part


class _Python(ast.NodeVisitor):
    def __init__(self, found, models_file):
        self.found, self.models_file, self.checking = found, models_file, False

    @staticmethod
    def _called(node):
        return getattr(node, 'attr', getattr(node, 'id', ''))

    def visit_Import(self, node):
        self.found.said.update(alias.name.rpartition('.')[2] for alias in node.names)

    visit_ImportFrom = visit_Import

    def visit_Name(self, node):
        self.found.said.add(node.id)

    def visit_ClassDef(self, node):
        self.found.said.add(node.name)
        for child in node.body:
            # a model's constraints and a form's boxes keep and draw: they are no reader; the order of its rows is one
            if isinstance(child, ast.ClassDef) and child.name == 'Meta':
                for line in child.body:
                    if isinstance(line, ast.Assign) and self._called(line.targets[0]) == 'ordering':
                        for text in self._texts(line.value):
                            self.found.add(text)
                continue
            if self.models_file and not isinstance(child, (ast.FunctionDef, ast.ClassDef)):
                continue                            # the model's own lines of its fields, and the lists its checks ask
            self.visit(child)
        for child in (*node.bases, *node.decorator_list):
            self.visit(child)

    def visit_Assign(self, node):
        if any(KEPT.search(self._called(target)) for target in node.targets):
            return
        self.generic_visit(node)

    def visit_FunctionDef(self, node):
        before, self.checking = self.checking, self.checking or bool(self.models_file and CHECKING.search(node.name))
        self.generic_visit(node)
        self.checking = before

    def visit_Attribute(self, node):
        # a record's check of its own value is no use of it; what it asks of another record is (a point's depth below
        # its unit's deepest)
        if isinstance(node.ctx, ast.Load) and not (self.checking and self._called(node.value) == 'self'):
            name = node.attr
            if name.startswith('get_') and name.endswith('_display'):
                name = name[4:-8]
            self.found.names[name].add(self._called(node.value))
            if name.endswith('_id'):
                self.found.names[name[:-3]].add(self._called(node.value))
            self.found.said.add(name)
        self.visit(node.value)

    def visit_Call(self, node):
        name = self._called(node.func)
        if name in WRITING:
            self.visit(node.func)
            for value in (*node.args, *(keyword.value for keyword in node.keywords)):
                if not isinstance(value, (ast.Tuple, ast.List)):
                    self.visit(value)
            return
        if name in NAMING and not self.checking:
            for argument in node.args:
                for text in self._texts(argument):
                    self.found.add(text)
        if name in COMPARING and not self.checking:
            for keyword in node.keywords:
                if keyword.arg and keyword.arg != 'defaults':
                    self.found.add(keyword.arg)
        self.generic_visit(node)

    @staticmethod
    def _texts(node):
        nodes = node.elts if isinstance(node, (ast.Tuple, ast.List, ast.Set)) else [node]
        return [each.value for each in nodes if isinstance(each, ast.Constant) and isinstance(each.value, str)
                and re.fullmatch(r'[-\w.]+', each.value)]

    def _listed(self, node):
        """A tuple or list of names kept for a query or a loop of getattr (READ = ('ph', 'temperature'))."""
        texts = self._texts(node)
        if len(texts) == len(node.elts) and not self.models_file:       # there: the boxes a kind of record has
            for text in texts:
                self.found.add(text)
        self.generic_visit(node)

    visit_Tuple = visit_List = visit_Set = _listed

    def visit_Subscript(self, node):
        if self._called(node.value) in ('cleaned_data', 'data', 'POST', 'errors'):
            self.visit(node.value)                  # what a form brings on its way to the column, not the column
        else:
            self.generic_visit(node)

    def visit_Dict(self, node):
        for value in node.values:                   # a key is what a dict gives, often to a write
            self.visit(value)

    def visit_Constant(self, node):
        if not isinstance(node.value, str):
            return
        if not self.models_file and re.fullmatch(r'[a-z]+(_[a-z0-9]+)+', node.value):
            self.found.quoted.add(node.value)
        if SQL.search(node.value):
            words = set(re.findall(r'[a-z_][a-z0-9_]*', node.value))
            self.found.said.update(words)
            for word in words:
                self.found.names[word].add('')


def _module(text, path):
    """The file's code; of a models file its classes and functions alone (the lists beside them are its checks')."""
    tree = ast.parse(text)
    if 'models' in path.as_posix():
        tree.body = [node for node in tree.body if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.Import, ast.ImportFrom))]
    return tree


def _template(text, found):
    text = re.sub(r'\{% comment %\}.*?\{% endcomment %\}|\{#.*?#\}', '', text, flags=re.DOTALL)
    for tag in re.findall(r'\{\{(.*?)\}\}|\{%(.*?)%\}', text, re.DOTALL):
        for path in re.findall(r'(?<![\w"\'/-])[A-Za-z_]\w*(?:\.\w+)*', re.sub(r'"[^"]*"|\'[^\']*\'', ' ', ' '.join(tag))):
            parts = [part[4:-8] if part.startswith('get_') and part.endswith('_display') else part for part in path.split('.')]
            found.add('.'.join(parts))
            for part in parts:
                if part.endswith('_id'):
                    found.names[part[:-3]].add('')


@cache
def readings():
    """{path relative to the project: Reading} of every file that can read a column."""
    from .datamap import project_apps
    found = {}
    folders = [Path(config.path) for config in project_apps()] + [ROOT / 'config', ROOT / 'templates', ROOT / 'sensors-ingest' / 'src']
    for path in sorted({path for folder in folders for kind in ('*.py', '*.html', '*.txt', '*.rs') for path in folder.rglob(kind)}):
        relative = path.relative_to(ROOT)
        if path.suffix == '.py' and _left_out(relative):
            continue
        text, reading = path.read_text(encoding='utf-8'), Reading()
        if path.suffix == '.py':
            _Python(reading, models_file='models' in relative.as_posix()).visit(_module(text, relative))
        elif path.suffix == '.rs':
            reading.said = set(re.findall(r'\w+', text))
            for word in reading.said:
                reading.names[word].add('')
        else:
            _template(text, reading)
            reading.said.add(relative.as_posix().removeprefix('templates/'))        # a tab's own template names its table
        found[relative.as_posix()] = reading
    _parts(found)
    return found


def _parts(found):
    """A part a template draws from its own folder (`{% include "reports/_standing.html" %}`) speaks of the same record: it names what the
    template names. A part of another folder (ui/) and those of the pages every tab starts with (crud/) are nobody's own."""
    from .crud import Resource
    everyones = {f'templates/{page}'.rpartition('/')[0] for page in (Resource.list_template, Resource.detail_template, Resource.form_template) if page}
    drawn = [(path, part) for path in found if path.endswith('.html') and path.rpartition('/')[0] not in everyones
             for part in re.findall(r'\{%-? *include +"([^"]+)"', (ROOT / path).read_text(encoding='utf-8'))]
    drawn = [(path, f'templates/{part}') for path, part in drawn
             if f'templates/{part}' in found and path.rpartition('/')[0] == f'templates/{part}'.rpartition('/')[0]]
    grew = True
    while grew:                                        # a part of a part
        grew = False
        for path, part in drawn:
            new = found[path].said - found[part].said
            found[part].said |= new
            grew = grew or bool(new)


@cache
def _by_name():
    """{name: [(path, Reading)]}: the look-up the columns are asked of."""
    found = defaultdict(list)
    for path, reading in readings().items():
        for name in {*reading.names, *reading.quoted}:
            found[name].append((path, reading))
    return found


def _snake(name):
    return re.sub(r'(?<!^)(?=[A-Z])', '_', name).lower()


@cache
def _project():
    """Every model of the project's apps, the link tables too (core.datamap.project_models, whatever a test puts there)."""
    from .datamap import project_apps
    return [model for config in project_apps() for model in config.get_models(include_auto_created=True)]


@cache
def _called(model):
    """What a record of the table is called: its model's name and its English one, as a variable's name is written."""
    return {_snake(model.__name__), english(model._meta.verbose_name).replace(' ', '_')}


def _short(model):
    """The last words of the table's names (`note` of a task's note)."""
    return {name.rpartition('_')[2] for name in _called(model)}


@cache
def _last_words(app=None):
    """{the last word of a table's names: how many tables have it}, of the project or of one app."""
    return Counter(short for model in _project() if app in (None, model._meta.app_label) for short in _short(model))


@cache
def _at_home(model):
    """(folder, {last words}): on the pages of its own app a last word leads to the table when no other table of the app
    ends so (`note.body` in templates/tasks is a task's note, though an acknowledgement has a note as well)."""
    app = model._meta.app_label
    return f'templates/{app}/', {short for short in _short(model) if _last_words(app)[short] == 1}


@cache
def _leads_to(model):
    """(the words that name the table in a file, the names of what leads to one of its records). The last word of its
    name leads to it too (`note.body` of a task's note, `sample.notes`) when no other table's name ends so."""
    from .crud import Resource
    meta = model._meta
    tabs = [tab for tab in Resource.registry if tab.model is model]
    words = {model.__name__, meta.db_table} | {tab.__name__ for tab in tabs} | {
        template for tab in tabs for template in (tab.list_template, tab.detail_template, tab.form_template) if template}
    roads = {meta.model_name, *_called(model),
             *(short for short in _short(model) if _last_words()[short] == 1)}
    roads |= {relation.field.name for relation in meta.related_objects}
    roads |= {field.remote_field.related_name for field in meta.get_fields()
              if isinstance(field, (models.ForeignKey, models.ManyToManyField)) and field.remote_field.related_name}
    return words, roads - {'+'}


@cache
def _owners():
    """{column name: how many of the project's tables have it}."""
    return Counter(column.name for model in _project() for column in model._meta.concrete_fields)


def of(model, column, sure=False):
    """The files that read `column` (a field) of `model`. A name only this table has counts wherever it stands; `sure`
    asks for more: the file names the table, or reads it off something called so (a stock movement's `voided_by`, worked
    out from its delete, is no reading of a probe day's)."""
    words, roads = _leads_to(model)
    home, near = _at_home(model)
    alone = not sure and _owners()[column.name] <= 1
    return [path for path, reading in _by_name().get(column.name, ())
            if alone or column.name in reading.names and (
                reading.said & words or reading.names[column.name] & (roads | near if path.startswith(home) else roads))]


def pages(paths):
    """Those of the files that draw something a person sees: a template, or Python that is no model, service or check."""
    return [path for path in paths if not path.endswith('.rs') and (path.endswith(('.html', '.txt')) or not NO_PAGE.search(path))]


def areas(paths):
    """The folders of the files, short enough for the map and as stable as the code's layout: 'farm/stock', 'reports'."""
    return sorted({path.rpartition('/')[0].removeprefix('templates/') or path for path in paths})
