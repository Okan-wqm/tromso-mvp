from django.apps import AppConfig


class ExperimentsConfig(AppConfig):
    name = 'experiments'

    def ready(self):
        from farm import placements

        from . import read, resources, sealing  # noqa: F401  resources declares the tab on Resource.registry
        # What a sealed cell is and who is granted what (core.sealing), and the seals of the experiments' records.
        sealing.register()

        # The chip beside a tank booked to an experiment on Production units, the meal board and the drawer (it fails open).
        placements.register(read.chips)
        # Until when a system is booked, said by the forms of a tank and of a system before the database refuses a move.
        placements.register_bookings(read.system_booked_until)
