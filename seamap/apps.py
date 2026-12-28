from django.apps import AppConfig


class SeamapConfig(AppConfig):
    """The sea chemistry map (README, Sea chemistry map): what Copernicus Marine publishes for the farm's sites, and the
    history of the sea's temperature and oxygen kept for them."""
    name = 'seamap'

    def ready(self):
        from farm.feeding import sea

        from .history import temperatures
        # the rations of a site fed by the open sea's temperature read its days here; the farm never imports this app
        sea.register(temperatures)
