#!/usr/bin/env python3
"""Emit only hex process argv/environment for the isolated publisher binary."""
import glob
import json
import os

result = []
for process_dir in glob.glob("/proc/[0-9]*"):
    try:
        if os.path.basename(os.readlink(process_dir + "/exe")) != "secure-publisher":
            continue
        result.append({
            "cmd": open(process_dir + "/cmdline", "rb").read().hex(),
            "env": open(process_dir + "/environ", "rb").read().hex(),
        })
    except (OSError, PermissionError):
        pass
print(json.dumps(result))
