from __future__ import annotations

import re
import unittest
from pathlib import Path


PLAYBOOK = Path(__file__).resolve().parents[2] / "deploy/ansible/deploy-phase43-public-gateway.yml"
LISTENER_PATTERN = re.compile(
    r"(?m)^\s*listen (?:443 ssl|127\.0\.0\.1:9445 ssl);\s*$"
)
PLAYBOOK_PATTERN = (
    r"regex_findall('(?m)^\\s*listen (?:443 ssl|127\\.0\\.0\\.1:9445 ssl);\\s*$')"
)


class LetCodeListenerGuardTest(unittest.TestCase):
    def test_playbook_preflight_and_cutover_guards_accept_only_known_listener_forms(self):
        source = PLAYBOOK.read_text(encoding="utf-8")
        self.assertEqual(source.count(PLAYBOOK_PATTERN), 2)

    def test_accepts_original_and_managed_loopback_listener(self):
        for config in (
            "listen 443 ssl;",
            "listen 127.0.0.1:9445 ssl;",
        ):
            with self.subTest(config=config):
                self.assertEqual(len(LISTENER_PATTERN.findall(config)), 1)

    def test_rejects_missing_duplicate_or_unexpected_listener(self):
        for config in (
            "listen 8080;",
            "listen 443 ssl;\nlisten 127.0.0.1:9445 ssl;",
            "listen 0.0.0.0:9445 ssl;",
        ):
            with self.subTest(config=config):
                self.assertNotEqual(len(LISTENER_PATTERN.findall(config)), 1)


if __name__ == "__main__":
    unittest.main()
