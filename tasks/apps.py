from django.apps import AppConfig


class TasksConfig(AppConfig):
    name = 'tasks'

    def ready(self):
        from farm.health import advice

        from . import resources  # noqa: F401  declares the tabs on Resource.registry
        from .advice import follow
        advice.register(follow)                 # what fish health recommends is a task for who keeps the fish
