"""One way to send an uploaded file to a person: after the view has checked who asks.

Django sends it itself, unless a proxy stands in front that can (settings.MEDIA_PROXY_PATH, set by deploy/compose.yml
alone): then the answer only names the file (X-Accel-Redirect) and nginx sends it from the uploads' volume, read-only
there (deploy/proxy). A slow reader then holds nothing of the web server and no space in the proxy, and a phone that lost
its link asks for the rest (Range), checked again like the first time. The view's headers go out either way."""
from urllib.parse import quote

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse
from django.utils.http import content_disposition_header


def send(stored, name, content_type, download=False):
    """The answer that sends the stored file (a FieldFile) under the `name` the person knows, shown in the browser or
    saved (`download`). 404 when it is gone from the storage."""
    if not settings.MEDIA_PROXY_PATH:
        try:
            stream = stored.storage.open(stored.name, 'rb')
        except FileNotFoundError:
            raise Http404 from None
        return FileResponse(stream, as_attachment=download, filename=name, content_type=content_type)
    if not stored.storage.exists(stored.name):
        raise Http404
    response = HttpResponse(content_type=content_type)
    if disposition := content_disposition_header(download, name):          # as FileResponse writes it
        response['Content-Disposition'] = disposition
    response['X-Accel-Redirect'] = settings.MEDIA_PROXY_PATH + quote(stored.name)
    return response
