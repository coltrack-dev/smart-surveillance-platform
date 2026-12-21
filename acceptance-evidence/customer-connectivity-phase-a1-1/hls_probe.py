#!/usr/bin/env python3
"""Probe protected HLS from the customer VM; viewer credentials arrive on stdin."""
import base64
import json
import sys
import urllib.request

credential = json.load(sys.stdin)
headers = {"Authorization": "Basic " + base64.b64encode(
    (credential["user"] + ":" + credential["secret"]).encode()).decode()}
request = urllib.request.Request(
    "http://192.168.13.128:28889/tenant-a/camera-1/index.m3u8", headers=headers)
try:
    response = urllib.request.urlopen(request, timeout=8)
    response.read(4096)
    print(response.status)
except Exception as error:
    print(getattr(error, "code", 0) or "FAILED")
