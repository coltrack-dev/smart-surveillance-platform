import importlib.util
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "scripts/streaming-monitoring.py"
SPEC = importlib.util.spec_from_file_location("streaming_monitoring", HELPER)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class StreamingMonitoringResourceSummaryTest(unittest.TestCase):
    def test_extracts_actual_prometheus_sample_ingestion_rate(self):
        self.assertEqual(MODULE.prometheus_sample_rate([
            {"value": [1, "2.5"]}, {"value": [1, "0.75"]}
        ]), 3.25)
        self.assertIsNone(MODULE.prometheus_sample_rate([]))

    def test_summarizes_per_service_samples_and_aggregate(self):
        samples = []
        for elapsed, cpu, memory, net_rx, disk_read in ((0, 1, 10, 100, 1000), (15, 3, 20, 160, 1300)):
            rows = []
            for service in MODULE.MONITOR_SERVICES:
                rows.append({"service": service, "cpu_percent": f"{cpu}%", "memory": f"{memory}MiB / 1GiB",
                             "pids": "4", "network_io": f"{net_rx}B / {net_rx + 1}B",
                             "block_io": f"{disk_read}B / {disk_read + 2}B"})
            samples.append({"elapsed_seconds": elapsed, "services": rows})

        per_service, aggregate = MODULE.summarize_resource_samples(samples)
        first = per_service[MODULE.MONITOR_SERVICES[0]]
        self.assertEqual(first["samples"], 2)
        self.assertEqual(first["cpu_percent_average"], 2)
        self.assertEqual(first["cpu_percent_maximum"], 3)
        self.assertEqual(first["memory_bytes_average"], 15 * 1024 * 1024)
        self.assertEqual(first["network_io_read_or_rx_delta_bytes"], 60)
        self.assertEqual(first["block_io_read_or_rx_delta_bytes"], 300)
        self.assertEqual(aggregate["cpu_percent_average"], len(MODULE.MONITOR_SERVICES) * 2)
        self.assertEqual(aggregate["cpu_percent_maximum"], len(MODULE.MONITOR_SERVICES) * 3)

    def test_rejects_service_without_samples(self):
        with self.assertRaisesRegex(RuntimeError, "no observations"):
            MODULE.summarize_resource_samples([])

    def test_measure_returns_summary_for_completed_capture(self):
        ids = [f"container-{index}" for index in range(len(MODULE.MONITOR_SERVICES))]
        rows = [{"Name": f"streaming-monitoring-{service}-1", "CPUPerc": "1.5%",
                 "MemUsage": "1MiB / 2GiB", "NetIO": "10kB / 20kB",
                 "BlockIO": "30kB / 40kB", "PIDs": "2"}
                for service in MODULE.MONITOR_SERVICES]
        with (patch.object(MODULE, "acceptance", return_value={"overall": "PASS"}),
              patch.object(MODULE, "compose", return_value=SimpleNamespace(returncode=0,
                                                                            stdout="\n".join(ids))),
              patch.object(MODULE, "run", return_value=SimpleNamespace(returncode=0,
                                                                        stdout="\n".join(map(json.dumps, rows)))),
              patch.object(MODULE, "write_json"), patch.object(MODULE, "baseline_check"),
              patch.object(MODULE.time, "monotonic", side_effect=[0, 601, 601]),
              patch.object(MODULE.time, "sleep")):
            result = MODULE.measure()
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["samples"], 1)
        self.assertEqual(set(result["per_service_observations"]), set(MODULE.MONITOR_SERVICES))


if __name__ == "__main__":
    unittest.main()
