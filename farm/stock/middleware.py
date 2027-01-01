"""A page's GET reads the stock lines of a batch once (farm.stock.read.read_once)."""
from . import read


class ReadOnceMiddleware:
    """A page that only reads (GET, HEAD) folds the same fish in its stock, its feeding figures and its estimates: their
    lines come from the database once. A request that may write reads them anew each time."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method not in ('GET', 'HEAD'):
            return self.get_response(request)
        with read.read_once():
            return self.get_response(request)
