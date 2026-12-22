"""The construction plan (action 1002) behind a chain of jobs."""
from __future__ import annotations

PLAN_ACTION = 1002


def plan_of_chain(root_id):
    """The plan a chain belongs to: its root, or the oldest plan job in the chain; None when it has none.

    Without ORDER BY + LIMIT on purpose. With them MariaDB walks the whole table by creation date instead of the
    chain's index, and a chain with no plan (every ordinary transport) took minutes and held a worker.
    """
    from apps.jobs.models import Job

    root = Job.objects.filter(pk=root_id, action_code=PLAN_ACTION).first()
    if root is not None:
        return root
    oldest = min(Job.objects.filter(root_job_id=root_id, action_code=PLAN_ACTION).order_by()
                 .values_list("created_at", "pk"), default=None)
    return Job.objects.filter(pk=oldest[1]).first() if oldest else None
