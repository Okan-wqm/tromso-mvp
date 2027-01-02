"""What an uploaded file is: told by its first bytes, never by its name or by the browser's word for its type. The one place that
reads them; what each area takes, and how large, is said where it is asked for (knowledge.models.document, farm.health.prescriptions).
An uploaded file is stored under a name of our own in MEDIA_ROOT and sent only by a view that checks who asks (core.sendfile)."""
import os

# kind: (the content type it is sent as, its first bytes)
KINDS = {'pdf': ('application/pdf', b'%PDF-'), 'jpg': ('image/jpeg', b'\xff\xd8\xff'), 'png': ('image/png', b'\x89PNG\r\n\x1a\n')}
NAME_LENGTH = 255


def kind_of(upload, kinds):
    """Which of `kinds` an upload is, '' for none of them. A PDF's mark may stand behind a few bytes that a program put before it."""
    stream = upload.file
    stream.seek(0)
    head = stream.read(1024)
    stream.seek(0)
    for kind in kinds:
        mark = KINDS[kind][1]
        if head.startswith(mark) or (kind == 'pdf' and mark in head):
            return kind
    return ''


def content_type(name):
    """The content type a stored file is sent as, by the extension our own name of it has."""
    return KINDS[os.path.splitext(name)[1].lstrip('.')][0]


def file_name(name, fallback):
    """An uploaded file's own name, as the person knows it, cut to the column with its extension kept."""
    name = os.path.basename(name or '') or fallback
    if len(name) <= NAME_LENGTH:
        return name
    stem, extension = os.path.splitext(name)
    return stem[:NAME_LENGTH - len(extension)] + extension
