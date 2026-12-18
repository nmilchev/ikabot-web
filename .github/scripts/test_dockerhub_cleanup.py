import importlib.util
import sys
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("dockerhub_cleanup.py")
SPEC = importlib.util.spec_from_file_location("dockerhub_cleanup", MODULE_PATH)
dockerhub_cleanup = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = dockerhub_cleanup
SPEC.loader.exec_module(dockerhub_cleanup)


class ClassifyTests(unittest.TestCase):
    def test_latest_is_always_kept(self):
        keep, delete = dockerhub_cleanup.classify({"latest"})
        self.assertEqual(keep, {"latest"})
        self.assertEqual(delete, set())

    def test_sha_tags_are_always_deleted(self):
        keep, delete = dockerhub_cleanup.classify({"latest", "sha-6740c57", "sha-c1a1395"})
        self.assertEqual(delete, {"sha-6740c57", "sha-c1a1395"})
        self.assertEqual(keep, {"latest"})

    def test_v_prefixed_version_tags_are_kept(self):
        keep, delete = dockerhub_cleanup.classify({"latest", "v0.2.87", "v0.2.86"})
        self.assertEqual(keep, {"latest", "v0.2.87", "v0.2.86"})
        self.assertEqual(delete, set())

    def test_bare_version_is_deleted_only_when_v_prefixed_twin_exists(self):
        keep, delete = dockerhub_cleanup.classify({"latest", "0.2.87", "v0.2.87", "0.2.86"})

        # 0.2.87 has a "v0.2.87" twin — it's a pure duplicate, safe to delete.
        self.assertIn("0.2.87", delete)
        self.assertIn("v0.2.87", keep)
        # 0.2.86 has no "v"-prefixed twin — left alone, something might rely on it.
        self.assertIn("0.2.86", keep)

    def test_unrecognised_tag_names_are_never_deleted(self):
        keep, delete = dockerhub_cleanup.classify({"latest", "staging", "pr-42", "nightly"})
        self.assertEqual(delete, set())
        self.assertEqual(keep, {"latest", "staging", "pr-42", "nightly"})

    def test_realistic_mixed_history_matches_expectations(self):
        tags = {
            "latest",
            "v0.2.87", "0.2.87", "sha-6740c57",
            "v0.2.86", "0.2.86", "sha-c1a1395",
            "v0.2.85", "0.2.85", "sha-91e1139",
        }
        keep, delete = dockerhub_cleanup.classify(tags)

        self.assertEqual(keep, {"latest", "v0.2.87", "v0.2.86", "v0.2.85"})
        self.assertEqual(
            delete,
            {"0.2.87", "sha-6740c57", "0.2.86", "sha-c1a1395", "0.2.85", "sha-91e1139"},
        )


class KeepLastTests(unittest.TestCase):
    """N-358: only the newest N versions stay, plus the ones still running somewhere."""

    def test_keeps_the_newest_by_version_not_by_text(self):
        tags = {"latest", "v0.28.9", "v0.28.10", "v0.28.11", "v0.27.99"}
        keep, delete = dockerhub_cleanup.classify(tags, keep_last=2)
        self.assertEqual(keep, {"latest", "v0.28.11", "v0.28.10"})
        self.assertEqual(delete, {"v0.28.9", "v0.27.99"})

    def test_a_version_in_use_is_never_deleted(self):
        keep, delete = dockerhub_cleanup.classify({"latest", "v0.6.19", "v0.6.18", "v0.1.190"}, keep_last=1, keep_extra={"v0.1.190"})
        self.assertEqual(keep, {"latest", "v0.6.19", "v0.1.190"})
        self.assertEqual(delete, {"v0.6.18"})

    def test_unknown_names_and_lone_bare_versions_still_stay(self):
        keep, delete = dockerhub_cleanup.classify({"latest", "eec97f2x", "0.1.0", "v0.2.0", "v0.1.9"}, keep_last=1)
        self.assertEqual(delete, {"v0.1.9"})
        self.assertIn("eec97f2x", keep)
        self.assertIn("0.1.0", keep)

    def test_keep_file_lines(self):
        import tempfile, os
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".txt", encoding="utf-8") as handle:
            handle.write("# em uso\nblackoneal/ikabot-web-agent:v0.6.15  # srv\n\nblackoneal/ikabot-web-supervisor:v0.4.1\n")
        try:
            self.assertEqual(dockerhub_cleanup.read_keep_file(handle.name),
                             {"blackoneal/ikabot-web-agent": {"v0.6.15"}, "blackoneal/ikabot-web-supervisor": {"v0.4.1"}})
        finally:
            os.unlink(handle.name)


class DigestTests(unittest.TestCase):
    """N-358: deleting a tag leaves the image; the image of a deleted tag goes too, unless a kept tag points to it."""

    def test_only_images_no_kept_tag_points_to(self):
        tags = [{"name": "latest", "digest": "sha256:new"}, {"name": "v0.2.0", "digest": "sha256:new"},
                {"name": "v0.1.9", "digest": "sha256:old"}, {"name": "v0.1.8", "digest": "sha256:older"},
                {"name": "v0.1.7", "digest": "sha256:new"}, {"name": "v0.1.6"}]
        self.assertEqual(dockerhub_cleanup.digests_to_delete(tags, {"v0.1.9", "v0.1.8", "v0.1.7", "v0.1.6"}),
                         ["sha256:old", "sha256:older"])

    def test_the_platform_images_go_after_their_index_unless_kept(self):
        tags = [{"name": "v2", "digest": "sha256:i2", "images": [{"digest": "sha256:amd2"}, {"digest": "sha256:shared"}]},
                {"name": "v1", "digest": "sha256:i1", "images": [{"digest": "sha256:amd1"}, {"digest": "sha256:shared"}]}]
        self.assertEqual(dockerhub_cleanup.digests_to_delete(tags, {"v1"}), ["sha256:i1", "sha256:amd1"])


if __name__ == "__main__":
    unittest.main()
