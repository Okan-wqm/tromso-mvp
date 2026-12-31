"""What the library asks of the server's settings before it starts."""
from django.conf import settings
from django.core.checks import Error, register


@register()
def readings_leave_the_pages_their_threads(app_configs, **kwargs):
    """knowledge.E001: a PDF being read holds one of the server's threads for up to KNOWLEDGE_READ_SECONDS, so the pages must
    keep most of them. One at a time is always allowed: a library that reads nothing takes no PDF."""
    at_once, threads = settings.KNOWLEDGE_READ_AT_ONCE, settings.SERVER_THREADS
    if at_once == 1 or 1 < at_once < threads / 2:
        return []
    return [Error(f'KNOWLEDGE_READ_AT_ONCE is {at_once}: with the web server\'s {threads} threads (GUNICORN_WORKERS x '
                  f'GUNICORN_THREADS) the pages would not keep most of them while PDFs are read.',
                  hint='Set it to 1 or more and less than half of the threads, or leave it out (a quarter of them).',
                  id='knowledge.E001')]
