from django.apps import AppConfig


class InventoryConfig(AppConfig):
    """The store (Operations › Storage, Company › Facility › Storage locations): its own app, with its own
    tables and migrations, on top of the farm's records (sites, feeds, suppliers, the feeding records)."""

    name = 'inventory'
    verbose_name = 'Storage'

    def ready(self):
        from farm.health import store

        from . import resources  # noqa: F401  declares the tab on Resource.registry
        from .sealing import declare_all
        from .takings import TakingsProvider
        declare_all()       # how this app's records are sealed (core.sealing)
        store.register(TakingsProvider())     # what a treatment took from the store, for the farm (SPEC 2.9)
