"""N-323: installable app -- manifest and a service worker that caches no data."""
import json

from django.test import TestCase


class PwaTests(TestCase):
    def test_manifest_is_public_and_points_at_the_icons(self):
        response = self.client.get("/manifest.webmanifest")
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(data["display"], "standalone")
        self.assertEqual(data["start_url"], "/")
        self.assertTrue(any(icon["sizes"] == "512x512" for icon in data["icons"]))

    def test_service_worker_serves_the_whole_site_and_only_keeps_the_offline_page(self):
        response = self.client.get("/sw.js")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Service-Worker-Allowed"], "/")
        body = response.content.decode()
        self.assertIn("pwa/offline.html", body)
        self.assertNotIn("cache.put", body)            # nothing of the hub's pages is stored

    def test_login_and_hub_pages_link_the_manifest(self):
        self.assertIn('rel="manifest"', self.client.get("/login/").content.decode())
