"""N-348: long upkeep work runs in a process of its own.

The web server recycles each of its processes after ~1000 requests (every 2-4 minutes with the agents'
heartbeats), and a thread started inside one dies with it: the backup (~6 min) and the usage collection
were cut in the middle and marked "Interrompido". A process started in its own session is not stopped
when the web process that started it is recycled; only a restart of the container stops it.
"""
import subprocess
import sys

from django.conf import settings


def launch(*args: str) -> None:
    """Run `manage.py hub_task <args>` detached; its output goes to the hub's log like the web server's."""
    subprocess.Popen(
        [sys.executable, str(settings.BASE_DIR / "manage.py"), "hub_task", *[str(a) for a in args]],
        stdin=subprocess.DEVNULL, start_new_session=True, close_fds=True,
    )
