"""What the data map (core.datamap) cannot read from the code, for the sea chemistry map's tables: what the server read from
Copernicus Marine (seamap/history.py), never typed by a person."""
from core.datamap import Screen, no, system

from .views import history as history_view, history_csv, history_fill


SCREENS = {
    'SeaPlace': Screen(
        create=(history_fill,), edit=(history_fill,),
        delete=no('one row a site and quantity, looked for again when the site moves; a deleted site keeps it'),
        read=(history_view, history_csv),
        columns={'*': system('where the site’s sea is read, as found for its coordinates and depth')},
        note='Written by the page and by `manage.py sea_history` (the server’s jobs).'),
    'SeaDay': Screen(
        create=(history_fill,), edit=(history_fill,),
        delete=no('a copy of a public figure: it holds a cell of the sea, not a site, and is read over, never deleted'),
        read=(history_view, history_csv),
        columns={'*': system('Copernicus Marine’s dataset, cell, depth level, day and value, and the day it was read')},
        note='Filled by the page and by `manage.py sea_history` (the server’s jobs).'),
}
