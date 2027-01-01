"""The files a management command is given on its command line: one that is not there, or cannot be read or written, is said in a
line with its name, before the command begins, never as a page of Python (a job that runs every minute would fill its log)."""
import os
from pathlib import Path

from django.core.management.base import CommandError


def text_of(path):
    """What the file holds; CommandError with its name when it cannot be read."""
    try:
        return Path(path).read_text(encoding='utf-8')
    except OSError as error:
        raise CommandError(f'{path} cannot be read ({error.strerror}): nothing was done.') from None
    except UnicodeDecodeError:
        raise CommandError(f'{path} is not a text file: nothing was done.') from None


def writable(path):
    """The path, when a file can be written there; asked before a long work whose result goes into it."""
    path = Path(path)
    folder = path.parent
    if path.is_dir() or not folder.is_dir() or not os.access(path if path.exists() else folder, os.W_OK):
        raise CommandError(f'{path} cannot be written (is its folder there, and yours to write in?): nothing was done.')
    return path
