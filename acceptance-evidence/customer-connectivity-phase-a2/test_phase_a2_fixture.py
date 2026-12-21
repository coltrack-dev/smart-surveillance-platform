"""Local regression tests for Phase A.2 fixture generation and Docker prefix parsing."""
from __future__ import annotations

import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from phase_a2_helpers import generate_fixture, inspect_fixture, parse_docker_prefix
from run_phase_a2_acceptance import (REMOTE_PUBLISHER_SUPERVISOR, REMOTE_SIGNAL_PID, REMOTE_WAIT_PID, Runner,
                                    hls_media_sequence_reset, parse_mediamtx_metrics)

EVIDENCE = Path(__file__).resolve().parent / "fixture-regression.json"


class PhaseA2FixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture_dir = tempfile.TemporaryDirectory(prefix="phase-a2-fixture-")
        cls.fixture_path = Path(cls.fixture_dir.name) / "source.ts"
        generate_fixture(cls.fixture_path)
        cls.diagnostics = inspect_fixture(cls.fixture_path)

    @classmethod
    def tearDownClass(cls):
        EVIDENCE.write_text(json.dumps({
            "scope": "local synthetic fixture and Docker prefix regression only",
            "status": "PASS" if cls.diagnostics["status"] == "PASS" else "FAIL",
            "fixture": cls.diagnostics,
            "root_cause": "Raw Annex-B H.264 carries no timestamps; ffprobe guessed frame rates from bitstream cadence. Timestamped MPEG-TS makes the required 15 fps measurable.",
            "runtime_acceptance": "NOT RUN",
        }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        EVIDENCE.chmod(0o600)
        cls.fixture_dir.cleanup()

    def test_generated_fixture_matches_workload(self):
        self.assertEqual(self.diagnostics["status"], "PASS", self.diagnostics)
        actual = self.diagnostics["actual"]
        self.assertEqual((actual["codec"], actual["width"], actual["height"]), ("h264", 640, 360))
        self.assertEqual((actual["r_frame_rate"], actual["avg_frame_rate"]), ("15/1", "15/1"))
        self.assertEqual(actual["frame_count"], 180)
        self.assertEqual(actual["keyframe_indices"], [0, 30, 60, 90, 120, 150])
        self.assertEqual(actual["gop_intervals_frames"], [30, 30, 30, 30, 30])
        self.assertGreaterEqual(actual["h264_payload_bitrate_kbit_s"], 360)
        self.assertLessEqual(actual["h264_payload_bitrate_kbit_s"], 440)

    def test_documented_docker_prefix_values(self):
        self.assertEqual(parse_docker_prefix(None), ["docker"])
        self.assertEqual(parse_docker_prefix("docker"), ["docker"])

    def test_empty_or_malformed_docker_prefix_is_rejected(self):
        for value in ("", "   ", "sudo -n docker", "sudo -n", "docker compose", "sudo docker", "docker;id", "'docker"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "exactly 'docker'"):
                parse_docker_prefix(value)

    def test_smoke_result_is_not_a_performance_profile(self):
        runner = object.__new__(Runner)
        runner.result = {"profiles": {}}
        runner.publisher_processes = {1: object()}
        runner.evidence_write = lambda: None
        viewer = SimpleNamespace(bytes_total=376, segments_downloaded=2, frames=15, fetch_errors=0, decode_errors=0,
                                 decoder_input_errors=0, request_diagnostics={}, playlist_types={"master": 1, "media": 1},
                                 partial_segments_seen=0, first_frame_at=time.monotonic(), started_at=time.monotonic(),
                                 first_frame_latency_seconds=lambda: 0.0)
        runner.start_publisher = lambda _index: None
        runner.start_viewer = lambda *_args: viewer
        publisher_session = {"id": "publisher-session", "path": "tenant-a/camera-1",
                             "state": "publish", "conns": ["connection-1"]}
        runner.sessions = lambda _path, *_args, **_kwargs: [publisher_session]
        runner.rtsps_connections = lambda **_kwargs: [{"id": "connection-1", "session": "publisher-session"}]
        runner.hls_muxers = lambda _path, **_kwargs: [{"path": "tenant-a/camera-1"}]
        runner.media_metrics = lambda _paths, **_kwargs: {"tenant-a/camera-1": {
            "paths_bytes_received": 1000, "hls_muxers_bytes_sent": 2000}}
        runner.stop_viewers = lambda _viewers: None

        def fake_stop_publisher(_index, *, progress, traffic_before):
            self.assertIsNotNone(traffic_before)
            for check in ("publisher_identity_before_stop", "signal_delivery", "process_termination",
                          "publisher_ssh_client_exit", "tcp_connection_closure", "mediamtx_publisher_removal",
                          "media_traffic_cessation"):
                progress(check, {"status": "PASS"})
            runner.publisher_processes.pop(1, None)

        runner.stop_publisher = fake_stop_publisher

        Runner.smoke_test(runner)

        self.assertEqual(runner.result["smoke_test"]["status"], "PASS", runner.result["smoke_test"])
        self.assertEqual(runner.result["smoke_test"]["performance_qualification"], "NOT RUN")
        self.assertEqual(runner.result["profiles"], {})

    def test_completed_smoke_checks_survive_later_shutdown_failure(self):
        runner = object.__new__(Runner)
        runner.result = {"profiles": {}}
        runner.publisher_processes = {1: object()}
        runner.evidence_write = lambda: None
        viewer = SimpleNamespace(bytes_total=376, segments_downloaded=2, frames=15, fetch_errors=0, decode_errors=0,
                                 decoder_input_errors=0, request_diagnostics={}, playlist_types={"master": 1, "media": 1},
                                 partial_segments_seen=0, first_frame_at=time.monotonic(), started_at=time.monotonic(),
                                 first_frame_latency_seconds=lambda: 0.0)
        session = {"id": "publisher-session", "path": "tenant-a/camera-1", "state": "publish",
                   "conns": ["connection-1"]}
        runner.start_publisher = lambda _index: None
        runner.start_viewer = lambda *_args: viewer
        runner.sessions = lambda _path, *_args, **_kwargs: [session]
        runner.rtsps_connections = lambda **_kwargs: [{"id": "connection-1", "session": "publisher-session"}]
        runner.hls_muxers = lambda _path, **_kwargs: [{"path": "tenant-a/camera-1"}]
        runner.media_metrics = lambda _paths, **_kwargs: {"tenant-a/camera-1": {
            "paths_bytes_received": 1000, "hls_muxers_bytes_sent": 2000}}
        runner.stop_viewers = lambda _viewers: None

        def fail_on_process_exit(_index, *, progress, traffic_before):
            self.assertIsNotNone(traffic_before)
            progress("publisher_identity_before_stop", {"status": "PASS"})
            progress("signal_delivery", {"status": "PASS"})
            progress("process_termination", {"status": "FAIL", "terminated": False})
            raise RuntimeError("publisher process remained alive")

        runner.stop_publisher = fail_on_process_exit
        Runner.smoke_test(runner)
        checks = runner.result["smoke_test"]["checks"]
        self.assertEqual(checks["publisher_startup"]["status"], "PASS")
        self.assertEqual(checks["hls_delivery_and_decode"]["status"], "PASS")
        self.assertEqual(checks["signal_delivery"]["status"], "PASS")
        self.assertEqual(checks["process_termination"]["status"], "FAIL")
        self.assertEqual(runner.result["smoke_test"]["status"], "FAIL")

    def test_shutdown_is_attempted_after_hls_delivery_failure(self):
        runner = object.__new__(Runner)
        runner.result = {"profiles": {}}
        runner.publisher_processes = {1: object()}
        runner.evidence_write = lambda: None
        viewer = SimpleNamespace(bytes_total=376, segments_downloaded=2, frames=0, fetch_errors=13, decode_errors=0,
                                 decoder_input_errors=0, request_diagnostics={"playlist": {"status_codes": {"401": 13}}},
                                 playlist_types={"master": 1, "media": 0}, partial_segments_seen=0,
                                 first_frame_at=None, started_at=time.monotonic(),
                                 first_frame_latency_seconds=lambda: None)
        session = {"id": "publisher-session", "path": "tenant-a/camera-1", "state": "publish",
                   "conns": ["connection-1"]}
        runner.start_publisher = lambda _index: None
        runner.start_viewer = lambda *_args: viewer
        runner.sessions = lambda _path, *_args, **_kwargs: [session]
        runner.rtsps_connections = lambda **_kwargs: [{"id": "connection-1", "session": "publisher-session"}]
        runner.hls_muxers = lambda _path, **_kwargs: [{"path": "tenant-a/camera-1"}]
        runner.media_metrics = lambda _paths, **_kwargs: {"tenant-a/camera-1": {
            "paths_bytes_received": 1000, "hls_muxers_bytes_sent": 2000}}
        runner.stop_viewers = lambda _viewers: None
        shutdown_calls = []

        def fake_stop_publisher(_index, *, progress, traffic_before):
            shutdown_calls.append(traffic_before is not None)
            for check in ("publisher_identity_before_stop", "signal_delivery", "process_termination",
                          "publisher_ssh_client_exit", "tcp_connection_closure", "mediamtx_publisher_removal",
                          "media_traffic_cessation"):
                progress(check, {"status": "PASS"})
            runner.publisher_processes.pop(1, None)

        runner.stop_publisher = fake_stop_publisher
        Runner.smoke_test(runner)

        checks = runner.result["smoke_test"]["checks"]
        self.assertEqual(shutdown_calls, [True])
        self.assertEqual(checks["hls_delivery_and_decode"]["status"], "FAIL")
        self.assertEqual(checks["hls_delivery_and_decode"]["delivery_status"], "PASS")
        self.assertEqual(checks["hls_delivery_and_decode"]["decode_status"], "FAIL")
        self.assertEqual(checks["signal_delivery"]["status"], "PASS")
        self.assertEqual(runner.result["smoke_test"]["status"], "FAIL")

    def test_remote_cleanup_command_is_valid_posix_shell(self):
        runner = object.__new__(Runner)
        runner.remote_dir = "/tmp/cc-a2-0123456789"
        runner.run_id = "0123456789"
        commands = []

        def fake_ssh(remote, **_kwargs):
            commands.append(remote)
            return SimpleNamespace(returncode=0)

        runner.ssh = fake_ssh
        self.assertEqual(Runner.cleanup_remote_test_directory(runner), "PASS")
        self.assertEqual(len(commands), 2)
        checked = subprocess.run(["sh", "-n", "-c", commands[1]], check=False, timeout=3)
        self.assertEqual(checked.returncode, 0)

    def test_publisher_session_filter_separates_readers_and_publishers(self):
        runner = object.__new__(Runner)
        rows = [
            {"id": "pub", "path": "tenant-a/camera-1", "state": "publish"},
            {"id": "reader", "path": "tenant-a/camera-1", "state": "read"},
            {"id": "idle", "path": "tenant-a/camera-1", "state": "idle"},
            {"id": "other", "path": "tenant-a/camera-10", "state": "publish"},
        ]
        runner.api = lambda _path, **_kwargs: {"items": rows}
        self.assertEqual([row["id"] for row in runner.publisher_sessions("tenant-a/camera-1")], ["pub"])
        self.assertEqual(len(runner.sessions("tenant-a/camera-1")), 3)

    def test_remote_signal_and_wait_probes_are_valid_python(self):
        import ast
        ast.parse(REMOTE_SIGNAL_PID)
        ast.parse(REMOTE_WAIT_PID)

    def test_remote_identity_probe_distinguishes_failure_categories(self):
        for category in ("process_already_exited", "pidfile_invalid", "executable_mismatch", "permission_denied",
                         "uid_mismatch", "process_start_time_mismatch"):
            self.assertIn(category, REMOTE_SIGNAL_PID)
        self.assertIn("start_time_ticks", REMOTE_SIGNAL_PID)
        self.assertIn("Uid:", REMOTE_SIGNAL_PID)

    def test_startup_marker_is_recorded_before_direct_child_handle_verification(self):
        source = Path(__file__).with_name("run_phase_a2_acceptance.py").read_text(encoding="utf-8")
        marker = source.index('"startup_marker": "received"')
        probe = source.index('"operation": "publisher_child_handle_verification"')
        self.assertLess(marker, probe)
        self.assertIn('"status": "PASS", "secure_publisher_ready": True', source[marker - 100:marker + 60])
        self.assertIn('process_dumpability_changed": False', source)

    def test_supervisor_stops_its_direct_child_without_cross_session_proc_access(self):
        with tempfile.TemporaryDirectory(prefix="phase-a2-supervisor-") as directory:
            child = Path(directory) / "secure-publisher-fixture"
            pidfile = Path(directory) / "publisher.pid"
            child.write_text("#!/usr/bin/env python3\nimport sys,time\nsys.stdin.read()\nprint('started:fixture', flush=True)\nwhile True: time.sleep(.05)\n", encoding="utf-8")
            child.chmod(0o700)
            process = subprocess.Popen(["python3", "-u", "-c", REMOTE_PUBLISHER_SUPERVISOR,
                                        str(child), str(pidfile)],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True)
            process.stdin.write("one\ntwo\nthree\nfour\nfive\nsix\nseven\neight\n")
            process.stdin.flush()
            self.assertEqual(process.stdout.readline().strip(), "started:secure-publisher")
            process.stdin.write("STOP\n")
            process.stdin.flush()
            process.stdin.close()
            self.assertEqual(process.wait(timeout=4), 0)
            self.assertEqual(process.stdout.readline().strip(), "stopped:secure-publisher:graceful")
            self.assertFalse(pidfile.exists())
            process.stdout.close()
            process.stderr.close()

    def test_supervisor_forces_its_direct_child_after_sigterm_grace_period(self):
        with tempfile.TemporaryDirectory(prefix="phase-a2-supervisor-force-") as directory:
            child = Path(directory) / "secure-publisher-fixture"
            pidfile = Path(directory) / "publisher.pid"
            child.write_text(
                "#!/usr/bin/env python3\nimport signal,sys,time\nsys.stdin.read()\n"
                "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                "print('started:fixture', flush=True)\nwhile True: time.sleep(.05)\n",
                encoding="utf-8")
            child.chmod(0o700)
            process = subprocess.Popen(["python3", "-u", "-c", REMOTE_PUBLISHER_SUPERVISOR,
                                        str(child), str(pidfile)],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True)
            process.stdin.write("one\ntwo\nthree\nfour\nfive\nsix\nseven\neight\n")
            process.stdin.flush()
            self.assertEqual(process.stdout.readline().strip(), "started:secure-publisher")
            process.stdin.write("STOP\n")
            process.stdin.flush()
            process.stdin.close()
            self.assertEqual(process.wait(timeout=4), 0)
            self.assertEqual(process.stdout.readline().strip(), "stopped:secure-publisher:forced")
            self.assertFalse(pidfile.exists())
            process.stdout.close()
            process.stderr.close()

    def test_mediamtx_1131_metrics_parse_exact_path_labels(self):
        fixture = '''# HELP paths_bytes_received bytes
# TYPE paths_bytes_received counter
paths_bytes_received{path="tenant-a/camera-1"} 1234
# TYPE hls_muxers_bytes_sent counter
hls_muxers_bytes_sent{path="tenant-a/camera-1"} 5678
'''
        parsed = parse_mediamtx_metrics(fixture, ["tenant-a/camera-1", "tenant-a/camera-10"])
        self.assertFalse(parsed["available"])
        self.assertEqual(parsed["totals"]["tenant-a/camera-1"],
                         {"paths_bytes_received": 1234.0, "hls_muxers_bytes_sent": 5678.0})
        self.assertEqual(parsed["diagnostics"]["missing_path_labels"]["tenant-a/camera-10"],
                         ["hls_muxers_bytes_sent", "paths_bytes_received"])
        self.assertEqual(parsed["diagnostics"]["schema_version"], "MediaMTX-1.13.1")

    def test_mediamtx_metrics_accept_name_labels_without_type_headers(self):
        fixture = '''paths_bytes_received{name="tenant-a/camera-1",state="ready"} 1234
hls_muxers_bytes_sent{name="tenant-a/camera-1"} 5678
'''
        parsed = parse_mediamtx_metrics(fixture, ["tenant-a/camera-1"])
        self.assertTrue(parsed["available"], parsed["diagnostics"])
        self.assertEqual(parsed["totals"]["tenant-a/camera-1"],
                         {"paths_bytes_received": 1234.0, "hls_muxers_bytes_sent": 5678.0})

    def test_hls_sequence_reset_is_replayed_after_publisher_reconnect(self):
        self.assertTrue(hls_media_sequence_reset(250, 0, 8))
        self.assertFalse(hls_media_sequence_reset(250, 243, 8))
        self.assertFalse(hls_media_sequence_reset(None, 0, 8))
        self.assertFalse(hls_media_sequence_reset(250, 0, 0))

    def test_metric_parser_reports_missing_family_and_unmatched_label(self):
        parsed = parse_mediamtx_metrics('# TYPE paths_bytes_received counter\npaths_bytes_received{path="other"} 9\n',
                                        ["tenant-a/camera-1"])
        self.assertEqual(parsed["diagnostics"]["missing_families"], ["hls_muxers_bytes_sent"])
        self.assertEqual(parsed["diagnostics"]["unmatched_path_label_count"], 1)
        self.assertEqual(parsed["diagnostics"]["missing_path_labels"]["tenant-a/camera-1"],
                         ["hls_muxers_bytes_sent", "paths_bytes_received"])

    def test_central_live_source_keeps_timestamps_continuous_without_file_looping(self):
        harness = Path(__file__).with_name("run_phase_a2_acceptance.py").read_text(encoding="utf-8")
        self.assertIn("testsrc2=size=640x360:rate=15", harness)
        self.assertIn("-c:v, libx264", harness)
        self.assertNotIn("-stream_loop,", harness)
        self.assertNotIn("/input/source.ts", harness)
        actual = self.diagnostics["actual"]
        self.assertEqual(actual["duration_seconds"], 12.0)
        self.assertLessEqual(actual["max_frame_interval_seconds"], 1 / 15 + .001)


if __name__ == "__main__":
    unittest.main()
