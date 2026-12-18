import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "scripts/publish-streaming-release.sh"
EXPECTED = {
    "camera-service": (".", "Dockerfile.service"),
    "stream-service": (".", "Dockerfile.service"),
    "identity-service": (".", "Dockerfile.service"),
    "websocket-service": (".", "Dockerfile.service"),
    "camera-gateway": (".", "Dockerfile.service"),
    "video-ingest-agent": ("agents/video-ingest-agent", "agents/video-ingest-agent/Dockerfile"),
    "broadcast-player": ("frontend", "frontend/Dockerfile"),
    "external-gateway": (".", "gateways/Dockerfile.external-gateway"),
    "gateway-agent": (".", "gateways/Dockerfile.gateway-agent"),
    "gateway-admin": (".", "gateways/Dockerfile.gateway-admin"),
}


class StreamingLocalBuildDefinitionsTest(unittest.TestCase):
    def test_local_build_space_guard_checks_docker_and_containerd_filesystems(self):
        source = BUILDER.read_text(encoding="utf-8")
        guard = source.split("local_storage_roots() {", 1)[1].split("validate_build_definition() {", 1)[0]
        self.assertIn("docker info --format '{{.DockerRootDir}}'", guard)
        self.assertIn("containerd config dump", guard)
        self.assertIn("df -Pk \"$storage_path\"", guard)
        self.assertIn("io.containerd.snapshotter", guard)
        self.assertIn('check_local_build_space "$min_free_gib"', source)
        self.assertIn('check_local_build_space 10', source)

    def test_all_ten_dockerfiles_resolve_inside_their_declared_contexts(self):
        source = BUILDER.read_text(encoding="utf-8")
        calls = re.findall(
            r"^build_image\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)",
            source,
            flags=re.MULTILINE,
        )
        actual = {service: (context, dockerfile) for service, context, dockerfile, _ in calls}

        self.assertEqual(len(calls), len(EXPECTED), "every application image must have one build definition")
        self.assertEqual(actual, EXPECTED)
        for service, (context, dockerfile) in actual.items():
            context_path = (ROOT / context).resolve()
            dockerfile_path = (ROOT / dockerfile).resolve()
            self.assertTrue(context_path.is_dir(), f"{service} context is missing")
            self.assertTrue(dockerfile_path.is_file(), f"{service} Dockerfile is missing")
            self.assertTrue(
                dockerfile_path.is_relative_to(context_path),
                f"{service} Dockerfile must be within its declared build context",
            )

        self.assertIn('repository_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"', source)
        self.assertEqual(source.count('--file "$dockerfile"'), 2,
                         "both local and registry builds must use the validated Dockerfile path")
        agent_dockerfile = (ROOT / "agents/video-ingest-agent/Dockerfile").read_text(encoding="utf-8")
        self.assertIn("target=/usr/local/cargo/registry", agent_dockerfile)
        self.assertIn("target=/usr/local/cargo/git", agent_dockerfile)
        self.assertNotIn("target=/build/target", agent_dockerfile,
                         "the executable copied from the builder must persist outside cache mounts")
        self.assertIn(
            "COPY --from=builder /build/target/release/video-ingest-agent /usr/local/bin/video-ingest-agent",
            agent_dockerfile,
        )
        validation_at = source.index("validate_build_definition camera-service")
        image_tag_check_at = source.index(
            'if [[ "$RELEASE_MODE" == local ]]; then\n  for service in "${release_services[@]}"; do'
        )
        build_call_at = source.index("build_image camera-service")
        self.assertLess(validation_at, image_tag_check_at)
        self.assertLess(validation_at, build_call_at)


if __name__ == "__main__":
    unittest.main()
