"""N-348: the upkeep work started by the Maintenance and Usage pages, in its own process (see background.py)."""
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Runs a backup, an optimisation or the usage collection already registered by the hub."

    def add_arguments(self, parser):
        parser.add_argument("task", choices=["maintenance", "usage"])
        parser.add_argument("args", nargs="*")

    def handle(self, *args, **options):
        task = options["task"]
        if task == "maintenance":
            if len(args) != 2:
                raise CommandError("maintenance <backup|optimize> <run id>")
            from apps.settings_app import maintenance

            maintenance.execute(args[0], args[1])
        else:
            if len(args) != 1:
                raise CommandError("usage <token>")
            from apps.settings_app import usage

            usage.execute(args[0])
