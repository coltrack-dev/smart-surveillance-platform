import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class StreamingDeployFinalizationTest(unittest.TestCase):
    def test_final_status_is_written_only_after_installed_manifest_matches_controller(self):
        playbook = (ROOT / "deploy/ansible/deploy-streaming.yml").read_text(encoding="utf-8")
        verify = playbook.split(
            "- name: Verify the installed release manifest checksum before recording acceptance", 1
        )[1].split("- name: Record live Flyway histories", 1)[0]
        save = playbook.split("- name: Save release and health status for operators", 1)[1].split(
            "- name: Record the current release as known-good", 1
        )[0]
        self.assertIn("sha256sum", verify)
        self.assertIn("streaming_installed_manifest_checksum.stdout.split()[0]", verify)
        self.assertIn("streaming_release_manifest_local", verify)
        self.assertIn("rstrip=false", verify)
        self.assertIn("'manifestSha256': streaming_installed_manifest_checksum.stdout.split()[0]", save)


if __name__ == "__main__":
    unittest.main()
