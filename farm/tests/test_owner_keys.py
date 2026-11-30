"""No map in the water code is keyed by an owner's bare id (review 14 of derived-fresh, R14-4, and review 1 of
water-tank-owner, F1): a sampling point's owner is a unit, a system or a piece of equipment, rows of three tables, so a
map keyed by its id alone may hold two owners under one key. Such a map is keyed by `owner_key` (its kind and its id,
farm/models/water_point.py), the one typed key; the forced-collision tests prove each map apart (farm/tests/
test_derived_fresh.py PlaceKeyTests).

The guard reads the syntax tree of every module of farm/water (no text pattern): in a key position (a subscript, a
dict's or a dict comprehension's key, the first argument of get/pop/setdefault, the left side of `in`) it refuses an
owner's id taken from a point, the shapes the reviews found: `<x>.owner.pk`, `<name>.pk` where `<name>` was bound
from `<x>.owner` in the same function, and `getattr(<x>, f'{<x>.owner_type}_id')`; and anywhere, one value that is the
id of one row or of another (`a.pk if ... else b.pk`: a point's id or a unit's, page_next's row key). Every one of them
was in the code before (the self-test feeds them back)."""
import ast
from pathlib import Path

from django.test import SimpleTestCase

WATER = Path(__file__).resolve().parents[1] / 'water'
KEYED_CALLS = {'get', 'pop', 'setdefault'}


def _is_owner(node, owners):
    """Whether `node` is a point's owner: `<x>.owner`, or a name bound from one (`owners`)."""
    return (isinstance(node, ast.Attribute) and node.attr == 'owner') or (isinstance(node, ast.Name)
                                                                           and node.id in owners)


def _bare_owner_id(node, owners):
    """Whether `node` is an owner's id taken from a point (the shapes in the module's docstring)."""
    if isinstance(node, ast.Attribute) and node.attr in ('pk', 'id') and _is_owner(node.value, owners):
        return True
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'getattr'
            and len(node.args) >= 2 and isinstance(node.args[1], ast.JoinedStr)):
        return any(isinstance(part, ast.FormattedValue) and isinstance(part.value, ast.Attribute)
                   and part.value.attr == 'owner_type' for part in node.args[1].values)
    return False


def _keys(node):
    """The expressions `node` uses as a map's key."""
    if isinstance(node, ast.Subscript):
        return [node.slice]
    if isinstance(node, ast.Dict):
        return [key for key in node.keys if key is not None]
    if isinstance(node, ast.DictComp):
        return [node.key]
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in KEYED_CALLS
            and node.args):
        return [node.args[0]]
    if isinstance(node, ast.Compare) and any(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops):
        return [node.left]
    return []


def _two_kinds_of_id(node):
    """Whether `node` is one value that is the id of one row or of another (`a.pk if ... else b.pk`)."""
    return isinstance(node, ast.IfExp) and all(isinstance(branch, ast.Attribute) and branch.attr in ('pk', 'id')
                                                for branch in (node.body, node.orelse))


def bare_owner_keys(source):
    """[line] of every key position in `source` that holds an owner's bare id, and of every value that is the id of one
    row or of another."""
    tree = ast.parse(source)
    found = [node.lineno for node in ast.walk(tree) if _two_kinds_of_id(node)]
    scopes = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))]
    for scope in [tree, *scopes]:
        owners = {target.id for node in ast.walk(scope) if isinstance(node, ast.Assign)
                  and isinstance(node.value, ast.Attribute) and node.value.attr == 'owner'
                  for target in node.targets if isinstance(target, ast.Name)}
        for node in ast.walk(scope):
            found += [key.lineno for key in _keys(node) if _bare_owner_id(key, owners)]
    return sorted(set(found))


class NoBareOwnerKeyTests(SimpleTestCase):
    def test_no_map_in_the_water_code_is_keyed_by_an_owners_bare_id(self):
        modules = sorted(WATER.rglob('*.py'))
        self.assertGreater(len(modules), 10)
        found = {str(path.relative_to(WATER.parent)): bare_owner_keys(path.read_text(encoding='utf-8'))
                 for path in modules}
        self.assertEqual({path: lines for path, lines in found.items() if lines}, {})

    def test_the_guard_finds_every_shape_the_reviews_found(self):
        """Each shape as it was in the code (read.middle_points, Context.middles, views._latest, points.share_notes,
        services._locked_points, page_next.latest_props), and their typed forms, which pass."""
        bare = [
            'def f(points):\n    return {point.owner.pk: point for point in points}\n',
            'def f(points, middles):\n    return middles.get(points[0].owner.pk)\n',
            'def f(points, by_owner):\n    for point in points:\n        by_owner[point.owner.pk].append(point)\n',
            'def f(point, totals):\n    owner = point.owner\n    total = totals.get(owner.pk, 0)\n'
            '    totals[owner.pk] = total\n',
            "def f(point, owners):\n    return owners[getattr(point, f'{point.owner_type}_id')]\n",
            'def f(point, seen):\n    return point.owner.pk in seen\n',
            "def f(at, point, owner):\n    return f'{at}-{point.pk if point else owner.pk}'\n",
        ]
        for source in bare:
            with self.subTest(source=source):
                self.assertTrue(bare_owner_keys(source))
        typed = [
            'def f(points):\n    return {owner_key(point.owner): point for point in points}\n',
            'def f(point, totals):\n    owner = point.owner\n    totals[owner_key(owner)] = 1\n',
            'def f(tier):\n    return [((SYSTEM, tier.owner.pk), 1)]\n',
            'def f(units, found):\n    return {unit.pk: found[owner_key(unit)] for unit in units}\n',
            "def f(at, point, owner):\n    return f'{at}-{point.pk if point else place_key(owner)}'\n",
        ]
        for source in typed:
            with self.subTest(source=source):
                self.assertEqual(bare_owner_keys(source), [])
