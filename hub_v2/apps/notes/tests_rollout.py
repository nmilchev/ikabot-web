from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AgentUpdateRequest, DockerHost, Node
from apps.orgs.models import Membership, Organization
from apps.orgs.services import default_organization

from .services import RegistryRelease


class GlobalRolloutTests(TestCase):
    def test_bulk_update_crosses_organizations_only_through_the_bound_host(self):
        principal = default_organization()
        customer = Organization.objects.create(name="Customer", slug="rollout-customer")
        admin = get_user_model().objects.create_superuser("rollout-admin", password="test")
        host = DockerHost._base_manager.create(name="platform", organization=principal, last_seen_at=timezone.now())
        other = DockerHost._base_manager.create(name="other", organization=principal, last_seen_at=timezone.now())
        agent = Node._base_manager.create(name="managed", organization=customer, docker_host=host,
            platform_managed=True, agent_version="0.6.0", agent_last_seen_at=timezone.now())
        own = Node._base_manager.create(name="customer-own-agent", organization=customer, docker_host=host,
            agent_version="0.6.0", agent_last_seen_at=timezone.now())
        release = RegistryRelease("agent", "blackoneal/ikabot-web-agent", "0.6.1", digest="sha256:" + "a" * 64)
        self.client.force_login(admin)
        with patch("apps.notes.views.get_registry_release", return_value=release):
            self.assertContains(self.client.get(reverse("notes:changelog")), "Atualizar todos (1)")
            url = reverse("notes:agents-update-all")
            self.client.post(url, {"version": "0.6.0"})
            self.assertFalse(AgentUpdateRequest._base_manager.exists())
            for _ in range(2):
                self.assertEqual(self.client.post(url, {"version": "0.6.1"}).status_code, 302)
        update = AgentUpdateRequest._base_manager.get()
        self.assertEqual(update.node, agent)
        self.assertFalse(AgentUpdateRequest._base_manager.filter(node=own).exists())

        def supervisor(machine):
            client = APIClient()
            client.credentials(HTTP_X_IKABOT_HOST_ID=str(machine.pk), HTTP_X_IKABOT_HOST_TOKEN=machine.new_enrollment_token)
            return client

        poll = reverse("agent-accounts:supervisor-update-next")
        report = reverse("agent-accounts:supervisor-update-status", kwargs={"update_id": update.pk})
        self.assertIsNone(supervisor(other).get(poll).data["update"])
        self.assertEqual(supervisor(host).get(poll).data["update"]["id"], str(update.pk))
        self.assertEqual(supervisor(other).post(report, {"status": "succeeded"}, format="json").status_code, 404)
        self.assertEqual(supervisor(host).post(report, {"status": "succeeded"}, format="json").status_code, 200)
        update.refresh_from_db()
        self.assertEqual(update.status, "succeeded")

    @patch("apps.notes.services.get_registry_release", return_value=RegistryRelease("agent", "repo", "0.6.1"))
    def test_customer_notice_lists_only_own_outdated_agents(self, release):
        customer = Organization.objects.create(name="Customer", slug="notice-customer")
        user = get_user_model()(username="notice-owner")
        user._own_organization = True
        user.set_password("test")
        user.save()
        Membership.objects.create(organization=customer, user=user, role="owner")
        Node._base_manager.create(name="PC cliente", organization=customer, agent_version="0.6.0")
        Node._base_manager.create(name="Agente gerenciado", organization=customer, agent_version="0.6.0", platform_managed=True)
        Node._base_manager.create(name="Outro cliente", organization=default_organization(), agent_version="0.6.0")
        self.client.force_login(user)
        response = self.client.get(reverse("dashboard:agent-release"))
        self.assertContains(response, "PC cliente")
        self.assertNotContains(response, "Agente gerenciado")
        self.assertNotContains(response, "Outro cliente")
        self.assertEqual(self.client.post(reverse("notes:agents-update-all"), {"version": "0.6.1"}).status_code, 404)
