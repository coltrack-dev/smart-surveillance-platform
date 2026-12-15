from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
spec = importlib.util.spec_from_file_location(
    "verify_portable_image_identity", Path(__file__).resolve().parents[1] / "verify-portable-image-identity.py"
)
identity = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(identity)


def digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def json_bytes(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode()


def descriptor(data: bytes, media_type: str) -> dict:
    return {"mediaType": media_type, "digest": digest(data), "size": len(data)}


class FakeDocker:
    def __init__(self, image: dict):
        self.image = image

    def __call__(self, args, **kwargs):
        if args[:3] != ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(args, 1, "", "missing")
        return subprocess.CompletedProcess(args, 0, json.dumps([self.image]), "")


class PortableImageIdentityTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.archive_path = self.root / "images.tar"
        self.manifest_path = self.root / "release-manifest.json"
        self.layer = b"sample layer content for a portable digest check\n"
        self.gzip_layer = gzip.compress(self.layer, mtime=0)
        self.diff_id = digest(self.layer)
        self.runtime_config = {
            "Entrypoint": ["/usr/local/bin/external-gateway"],
            "Cmd": None,
            "Env": ["PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"],
            "User": "10001:10001",
            "WorkingDir": None,
            "Labels": {"org.opencontainers.image.revision": "3d307707b4165a5862102e20f9b8ae35e503f990"},
        }
        self.config = {
            "architecture": "amd64",
            "os": "linux",
            "config": self.runtime_config,
            "rootfs": {"type": "layers", "diff_ids": [self.diff_id]},
        }
        config_blob = json_bytes(self.config)
        config_descriptor = descriptor(config_blob, "application/vnd.oci.image.config.v1+json")
        layer_descriptor = descriptor(self.gzip_layer, "application/vnd.oci.image.layer.v1.tar+gzip")
        platform_manifest = {
            "schemaVersion": 2,
            "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "config": config_descriptor,
            "layers": [layer_descriptor],
        }
        platform_manifest_blob = json_bytes(platform_manifest)
        platform_descriptor = descriptor(platform_manifest_blob, "application/vnd.oci.image.manifest.v1+json")
        platform_descriptor["platform"] = {"os": "linux", "architecture": "amd64"}
        attestation = json_bytes({"schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json"})
        attestation_descriptor = descriptor(attestation, "application/vnd.oci.image.manifest.v1+json")
        attestation_descriptor["platform"] = {"os": "unknown", "architecture": "unknown"}
        index_blob = json_bytes({
            "schemaVersion": 2,
            "mediaType": "application/vnd.oci.image.index.v1+json",
            "manifests": [platform_descriptor, attestation_descriptor],
        })
        root_descriptor = descriptor(index_blob, "application/vnd.oci.image.index.v1+json")
        self.archive_digest = root_descriptor["digest"]
        self.config_digest = config_descriptor["digest"]
        self.blobs = {
            f"blobs/sha256/{digest(index_blob)[7:]}": index_blob,
            f"blobs/sha256/{digest(platform_manifest_blob)[7:]}": platform_manifest_blob,
            f"blobs/sha256/{digest(attestation)[7:]}": attestation,
            f"blobs/sha256/{digest(config_blob)[7:]}": config_blob,
            f"blobs/sha256/{digest(self.gzip_layer)[7:]}": self.gzip_layer,
        }
        self.index = {
            "schemaVersion": 2,
            "mediaType": "application/vnd.oci.image.index.v1+json",
            "manifests": [{
                **root_descriptor,
                "annotations": {
                    "io.containerd.image.name": "docker.io/surveillance/external-gateway:v4.2.6-demo.1"
                },
            }],
        }
        for image_name, reference in [
            ("surveillance/gateway-admin:v4.2.6-demo.1", "gateway-admin"),
            ("library/nginx:1.28.0-alpine", "external-edge"),
        ]:
            self.index["manifests"].append({
                **root_descriptor,
                "annotations": {"io.containerd.image.name": f"docker.io/{image_name}"},
            })
        self._write_archive()
        self.manifest = {
            "platform": "linux/amd64",
            "sourceRevision": "3d307707b4165a5862102e20f9b8ae35e503f990",
            "images": [{
                "name": "external-gateway",
                "reference": "surveillance/external-gateway:v4.2.6-demo.1",
                "tag": "surveillance/external-gateway:v4.2.6-demo.1",
                "digest": self.archive_digest,
                "imageId": self.archive_digest,
                "sourceRevision": "3d307707b4165a5862102e20f9b8ae35e503f990",
            }, {
                "name": "gateway-admin",
                "reference": "surveillance/gateway-admin:v4.2.6-demo.1",
                "tag": "surveillance/gateway-admin:v4.2.6-demo.1",
                "digest": self.archive_digest,
                "imageId": self.archive_digest,
                "sourceRevision": "3d307707b4165a5862102e20f9b8ae35e503f990",
            }],
            "thirdPartyImages": [{
                "name": "external-edge",
                "tag": "nginx:1.28.0-alpine",
                "imageId": self.archive_digest,
                "registryDigests": [f"nginx@{self.archive_digest}"],
            }],
        }
        self._write_manifest()
        self.inspect = {
            "Id": self.config_digest,
            "Os": "linux",
            "Architecture": "amd64",
            "RootFS": {"Type": "layers", "Layers": [self.diff_id]},
            "Config": dict(self.runtime_config),
        }

    def tearDown(self):
        self.temporary.cleanup()

    def _write_archive(self):
        with tarfile.open(self.archive_path, "w") as archive:
            for name, data in self.blobs.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, __import__("io").BytesIO(data))
            index = json_bytes(self.index)
            info = tarfile.TarInfo("index.json")
            info.size = len(index)
            archive.addfile(info, __import__("io").BytesIO(index))

    def _write_manifest(self):
        self.manifest_path.write_text(json.dumps(self.manifest))

    def run_verify(self, image=None, expected_hash=None):
        return identity.verify(
            self.manifest_path,
            self.archive_path,
            expected_hash or identity.sha256_file(self.archive_path),
            "external-gateway",
            FakeDocker(image or self.inspect),
        )

    def test_accepts_oci_index_id_locally_and_config_id_on_legacy_engine(self):
        result = self.run_verify()
        self.assertEqual(result[0]["archiveImageDigest"], self.archive_digest)
        self.assertEqual(result[0]["configDigest"], self.config_digest)
        self.assertEqual(result[0]["dockerImageId"], self.config_digest)
        containerd_image = {**self.inspect, "Id": self.archive_digest}
        self.assertEqual(self.run_verify(containerd_image)[0]["dockerImageId"], self.archive_digest)

    def test_accepts_legacy_docker_save_archive_by_config_digest(self):
        config_blob = json_bytes(self.config)
        config_digest = digest(config_blob)
        layers = ["layer.tar"]
        rows = [{
            "Config": config_digest[7:] + ".json",
            "RepoTags": [
                "surveillance/external-gateway:v4.2.6-demo.1",
                "surveillance/gateway-admin:v4.2.6-demo.1",
                "nginx:1.28.0-alpine",
            ],
            "Layers": layers,
        }]
        with tarfile.open(self.archive_path, "w") as archive:
            for name, data in [(rows[0]["Config"], config_blob), ("layer.tar", self.layer),
                               ("manifest.json", json_bytes(rows))]:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, __import__("io").BytesIO(data))
        self.manifest["images"][0]["imageId"] = config_digest
        self.manifest["images"][0]["digest"] = config_digest
        self.manifest["images"][1]["imageId"] = config_digest
        self.manifest["images"][1]["digest"] = config_digest
        self.manifest["thirdPartyImages"][0]["imageId"] = config_digest
        self.manifest["thirdPartyImages"][0]["registryDigests"] = ["nginx@" + config_digest]
        self._write_manifest()
        legacy_image = {**self.inspect, "Id": config_digest}
        self.assertEqual(len(self.run_verify(legacy_image)), 3)

    def test_rejects_modified_runtime_configuration_even_when_diff_ids_match(self):
        changed = {**self.inspect, "Config": {**self.runtime_config, "Entrypoint": ["/tmp/other"]}}
        with self.assertRaisesRegex(identity.VerificationError, "runtime configuration"):
            self.run_verify(changed)

    def test_rejects_modified_image_config_digest(self):
        changed = {**self.inspect, "Id": "sha256:" + "a" * 64}
        with self.assertRaisesRegex(identity.VerificationError, "image ID"):
            self.run_verify(changed)

    def test_rejects_modified_config_blob_in_archive(self):
        config_name = f"blobs/sha256/{self.config_digest[7:]}"
        self.blobs[config_name] += b"tampered-runtime-config"
        self._write_archive()
        with self.assertRaisesRegex(identity.VerificationError, "blob digest"):
            self.run_verify()

    def test_rejects_wrong_archive_architecture(self):
        nested = json.loads(self.blobs["blobs/sha256/" + self.archive_digest[7:]])
        for item in nested["manifests"]:
            platform = item.get("platform") or {}
            if platform.get("os") == "linux" and platform.get("architecture") == "amd64":
                platform["architecture"] = "arm64"
        bad_blob = json_bytes(nested)
        old_digest = self.archive_digest
        self.blobs.pop("blobs/sha256/" + old_digest[7:])
        self.blobs["blobs/sha256/" + digest(bad_blob)[7:]] = bad_blob
        self.archive_digest = digest(bad_blob)
        for item in self.index["manifests"]:
            item["digest"] = self.archive_digest
            item["size"] = len(bad_blob)
        for record in self.manifest["images"] + self.manifest["thirdPartyImages"]:
            record["imageId"] = self.archive_digest
            if "digest" in record:
                record["digest"] = self.archive_digest
            if "registryDigests" in record:
                record["registryDigests"] = ["nginx@" + self.archive_digest]
        self._write_archive()
        self._write_manifest()
        with self.assertRaisesRegex(identity.VerificationError, "exactly one linux/amd64"):
            self.run_verify()

    def test_rejects_altered_layer_blob(self):
        with tarfile.open(self.archive_path, "w") as archive:
            for name, data in self.blobs.items():
                changed = data + b"tamper" if name.endswith(digest(self.gzip_layer)[7:]) else data
                info = tarfile.TarInfo(name)
                info.size = len(changed)
                archive.addfile(info, __import__("io").BytesIO(changed))
            index = json_bytes(self.index)
            info = tarfile.TarInfo("index.json")
            info.size = len(index)
            archive.addfile(info, __import__("io").BytesIO(index))
        with self.assertRaisesRegex(identity.VerificationError, "layer size"):
            self.run_verify()

    def test_rejects_image_substitution_by_archive_reference(self):
        self.index["manifests"][0]["annotations"]["io.containerd.image.name"] = "docker.io/surveillance/other:v4.2.6-demo.1"
        self._write_archive()
        with self.assertRaisesRegex(identity.VerificationError, "matching image reference"):
            self.run_verify()

    def test_rejects_archive_checksum_mismatch(self):
        with self.assertRaisesRegex(identity.VerificationError, "archive SHA-256"):
            self.run_verify(expected_hash="0" * 64)

    def test_rejects_loaded_rootfs_diff_id_mismatch(self):
        changed = {**self.inspect, "RootFS": {"Type": "layers", "Layers": ["sha256:" + "b" * 64]}}
        with self.assertRaisesRegex(identity.VerificationError, "RootFS DiffIDs"):
            self.run_verify(changed)


if __name__ == "__main__":
    unittest.main()
