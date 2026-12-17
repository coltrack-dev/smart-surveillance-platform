#!/usr/bin/env python3
"""Read-only published-port checks and isolation checks for Compose deployments."""

import argparse
import ipaddress
import json
import re
import socket
import subprocess
import sys
from pathlib import Path


def run(args: list[str]) -> str:
    result = subprocess.run(args, check=False, capture_output=True, text=True)
    if result.returncode:
        raise ValueError("a read-only Docker preflight command failed")
    return result.stdout


def check_loopback_ports(config: dict, owned_ports: set[tuple[str, int]]) -> int:
    ports = set()
    for service in config.get("services", {}).values():
        for port in service.get("ports", []):
            host_ip = port.get("host_ip", "")
            if host_ip not in ("127.0.0.1", "::1"):
                raise ValueError("Compose published ports must bind to loopback")
            ports.add((host_ip, int(port["published"])))
    for host_ip, port in sorted(ports):
        if (host_ip, port) in owned_ports:
            continue
        family = socket.AF_INET6 if ":" in host_ip else socket.AF_INET
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.bind((host_ip, port, 0, 0) if family == socket.AF_INET6 else (host_ip, port))
    return len(ports)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--status-file", required=True)
    parser.add_argument("--pending-file", required=True)
    parser.add_argument("--ports-only", action="store_true",
                        help="check Compose loopback port conflicts without local rehearsal isolation checks")
    options, compose_args = parser.parse_known_args()
    try:
        if compose_args and compose_args[0] == "--":
            compose_args = compose_args[1:]
        if not options.ports_only and not re.fullmatch(r"phase[0-9]+[a-z0-9]*-[a-z0-9-]+", options.project):
            raise ValueError("local isolated project must use a phase-prefixed project name")
        existing = run(["docker", "ps", "--all", "--quiet", "--filter",
                        f"label=com.docker.compose.project={options.project}"]).split()
        if (not options.ports_only and existing
                and not (Path(options.status_file).is_file() or Path(options.pending_file).is_file())):
            raise ValueError("project name already has containers but no matching release status or recovery journal")
        owned_ports = set()
        if existing:
            owned_containers = json.loads(run(["docker", "inspect", *existing]))
            for container in owned_containers:
                for bindings in (container.get("NetworkSettings", {}).get("Ports") or {}).values():
                    for binding in bindings or []:
                        address = binding.get("HostIp", "")
                        if address in ("127.0.0.1", "::1"):
                            owned_ports.add((address, int(binding["HostPort"])))

        config = json.loads(run(["docker", "compose", *compose_args, "config", "--format", "json"]))
        ports_checked = check_loopback_ports(config, owned_ports)

        if options.ports_only:
            print(json.dumps({"result": "PASS", "project": options.project,
                              "loopbackPortsChecked": ports_checked,
                              "existingProjectContainers": len(existing)}))
            return 0

        requested = []
        for network in config.get("networks", {}).values():
            for item in network.get("ipam", {}).get("config", []):
                if item.get("subnet"):
                    requested.append(ipaddress.ip_network(item["subnet"], strict=False))
        existing_ids = run(["docker", "network", "ls", "--quiet"]).split()
        existing_networks = json.loads(run(["docker", "network", "inspect", *existing_ids])) if existing_ids else []
        for network in existing_networks:
            if (network.get("Labels") or {}).get("com.docker.compose.project") == options.project:
                continue
            for config_item in network.get("IPAM", {}).get("Config") or []:
                subnet = config_item.get("Subnet")
                if not subnet:
                    continue
                occupied = ipaddress.ip_network(subnet, strict=False)
                if any(candidate.overlaps(occupied) for candidate in requested):
                    raise ValueError("a rehearsal subnet overlaps an existing Docker network")

        print(json.dumps({"result": "PASS", "project": options.project,
                          "loopbackPortsChecked": ports_checked, "subnetsChecked": len(requested),
                          "existingProjectContainers": len(existing)}))
        return 0
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"deployment preflight failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
