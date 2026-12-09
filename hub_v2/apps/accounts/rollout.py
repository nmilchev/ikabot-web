"""Agent update eligibility and queueing shared by the administrative actions."""
from django.db import transaction
from django.db.models import Q

from apps.orgs.services import DEFAULT_SLUG

from .models import AgentUpdateRequest, Node
from .services.agent_versions import classify_agent_version


def centrally_managed_nodes():
    return Node._base_manager.filter(Q(platform_managed=True) | Q(organization__slug=DEFAULT_SLUG))


def eligible(node, release):
    return (
        not release.error
        and bool(release.digest.startswith("sha256:"))
        and node.active
        and node.is_online
        and node.supervisor_is_online
        and classify_agent_version(node.agent_version, release.version).code == "outdated"
    )


def enqueue(nodes, release, actor):
    """Lock each node and revalidate. Repeated or overlapping requests remain safe."""
    count = 0
    for node_id in nodes.order_by("pk").values_list("pk", flat=True).iterator():
        with transaction.atomic():
            node = nodes.select_for_update().filter(pk=node_id).first()
            if node is None or not eligible(node, release):
                continue
            if AgentUpdateRequest._base_manager.filter(node=node, status__in=["queued", "running"]).exists():
                continue
            AgentUpdateRequest._base_manager.create(
                node=node, requested_by=actor, target_version=release.version,
                target_image=f"{release.repository}@{release.digest}",
            )
            count += 1
    return count
