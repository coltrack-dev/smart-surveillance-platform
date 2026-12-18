#!/usr/bin/env python3
"""Isolated Phase 4.4C.3 Agent/Prometheus/Grafana acceptance runner."""
import argparse, json, os, secrets, socket, subprocess, tempfile, time, urllib.error, urllib.request, uuid
import base64, re, urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
COMPOSE = Path(__file__).with_name("phase44c3-runtime.compose.yml")
IMAGE = os.environ.get("AGENT_IMAGE", "surveillance/video-ingest-agent:phase44c3-20261218")

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]

def request(url, token=None, data=None, method=None):
    headers = {}
    if token: headers["Authorization"] = f"Bearer {token}"
    if data is not None: headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as response: return response.status, response.read()
    except urllib.error.HTTPError as e: return e.code, e.read()
    except (urllib.error.URLError, OSError, TimeoutError): return 0, b""

def family_value(exposition, family, camera, extra=None):
    for line in exposition.splitlines():
        if not line.startswith(family+"{") or f'camera_id="{camera}"' not in line: continue
        if extra and not all(f'{key}="{value}"' in line for key,value in extra.items()): continue
        try: return float(line.rsplit(" ",1)[1])
        except (ValueError, IndexError): return None
    return None

def container_proc(container, pid):
    stat=subprocess.check_output(["docker","exec",container,"cat",f"/proc/{pid}/stat"],text=True).strip()
    fields=stat.rsplit(") ",1)[1].split()
    ticks=int(fields[11])+int(fields[12]); rss_pages=int(fields[21])
    return {"cpu_seconds":ticks/os.sysconf("SC_CLK_TCK"),"rss_bytes":rss_pages*os.sysconf("SC_PAGE_SIZE"),"start_ticks":int(fields[19])}

def grafana_query(base,password,expr):
    body={"from":"now-15m","to":"now","queries":[{"refId":"A","datasource":{"type":"prometheus","uid":"prometheus"},"expr":expr,"editorMode":"code","range":True,"instant":False,"intervalMs":2000,"maxDataPoints":1000}]}
    req=urllib.request.Request(base+"/api/ds/query",data=json.dumps(body).encode(),headers={"Authorization":"Basic "+base64.b64encode(("admin:"+password).encode()).decode(),"Content-Type":"application/json"},method="POST")
    with urllib.request.urlopen(req,timeout=15) as response: return response.status,json.loads(response.read())

def compose(project, env, *args):
    subprocess.run(["docker", "compose", "-p", project, "-f", str(COMPOSE), *sum((["--env-file", str(env)] for _ in []), []), *args], check=True, cwd=ROOT)

def main():
    parser=argparse.ArgumentParser(); parser.add_argument("--agent-only",action="store_true"); args=parser.parse_args()
    project = "phase44c3-runtime-" + uuid.uuid4().hex[:10]
    evidence_dir = ROOT / "acceptance-evidence" / (project + "-" + time.strftime("%Y%m%d"))
    evidence_dir.mkdir(parents=True, exist_ok=False)
    result = {"project": project, "image": IMAGE, "checks": {}, "measurements": {}, "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    temp = tempfile.TemporaryDirectory(prefix="phase44c3-")
    cfg = Path(temp.name); token = secrets.token_urlsafe(32); grafana_password = secrets.token_urlsafe(20)
    # The random test token is visible only inside this mode-0700 temp directory;
    # the file itself is readable by Prometheus' non-root container UID.
    os.chmod(cfg,0o700)
    (cfg / "agent-token").write_text(token); (cfg / "agent-token").chmod(0o444)
    (cfg / "prometheus.yml").write_text("global:\n  scrape_interval: 2s\nscrape_configs:\n  - job_name: video-ingest-agent\n    metrics_path: /metrics\n    scrape_interval: 2s\n    authorization:\n      type: Bearer\n      credentials_file: /run/secrets/agent-token\n    static_configs:\n      - targets: [video-ingest-agent:8098]\n")
    (cfg / "grafana-datasource.yml").write_text("apiVersion: 1\ndatasources:\n  - name: Prometheus\n    uid: prometheus\n    type: prometheus\n    access: proxy\n    url: http://prometheus:9090\n    isDefault: true\n")
    (cfg / "dashboard-provider.yml").write_text("apiVersion: 1\nproviders:\n  - name: acceptance\n    orgId: 1\n    folder: Infrastructure\n    type: file\n    options:\n      path: /var/lib/grafana/dashboards\n")
    grafana_id = subprocess.check_output(["docker", "inspect", "phase44b-monitoring-smoke-grafana-1", "--format", "{{.Image}}"], text=True).strip()
    ports = {"AGENT_PORT": free_port(), "PROM_PORT": free_port(), "GRAFANA_PORT": free_port(), "MTX_RTSP_PORT": free_port(), "MTX_METRICS_PORT": free_port()}
    env = cfg / "compose.env"
    vals = {"AGENT_IMAGE": IMAGE, "AGENT_TOKEN": token, "GRAFANA_PASSWORD": grafana_password, "GRAFANA_IMAGE": grafana_id, "ACCEPTANCE_CONFIG_DIR": str(cfg), "REPO_ROOT": str(ROOT), **ports}
    # Compose ports are loopback-only; all service-to-service communication stays on this project network.
    source = COMPOSE.read_text()
    for old,new in [("127.0.0.1:18554:8554",f"127.0.0.1:{ports['MTX_RTSP_PORT']}:8554"),("127.0.0.1:19998:9998",f"127.0.0.1:{ports['MTX_METRICS_PORT']}:9998"),("127.0.0.1:18098:8098",f"127.0.0.1:{ports['AGENT_PORT']}:8098"),("127.0.0.1:19090:9090",f"127.0.0.1:{ports['PROM_PORT']}:9090"),("127.0.0.1:13000:3000",f"127.0.0.1:{ports['GRAFANA_PORT']}:3000")]: source=source.replace(old,new)
    runtime_compose = cfg / "runtime.compose.yml"; runtime_compose.write_text(source)
    compose_args=["docker","compose","-p",project,"-f",str(runtime_compose),"--env-file",str(env)]
    env.write_text("".join(f"{k}={v}\n" for k,v in vals.items())); env.chmod(0o600)
    def run(*args): subprocess.run([*compose_args,*args],check=True,cwd=ROOT)
    base=f"http://127.0.0.1:{ports['AGENT_PORT']}"; auth={"Authorization":f"Bearer {token}"}
    try:
        services=["mediamtx","source-a","source-b","video-ingest-agent"] if args.agent_only else []
        run("up","-d",*services)
        for _ in range(60):
            code,_=request(base+"/health")
            if code==200: break
            time.sleep(1)
        code,_=request(base+"/metrics"); assert code==401; result["checks"]["unauthorized_metrics"]="PASS"
        code,_=request(base+"/metrics",token); assert code==200; result["checks"]["authenticated_metrics"]="PASS"
        ids=[str(uuid.uuid4()),str(uuid.uuid4())]
        for i,camera in enumerate(ids):
            body={"cameraId":camera,"rtspUrl":f"rtsp://mediamtx:8554/source-{'a' if i==0 else 'b'}","output":{"type":"RTSP","url":f"rtsp://mediamtx:8554/{camera}"},"outputProbeUrl":f"rtsp://acceptance-reader:synthetic-only@mediamtx:8554/{camera}","reconnect":True}
            code,_=request(base+"/v1/pipelines",token,body,"POST"); assert code in (200,201,202),code
        def metrics(): return request(base+"/metrics",token)[1].decode()
        state=[]
        for _ in range(60):
            text=metrics()
            state_code,state_body=request(base+"/v1/pipelines",token)
            try: state=json.loads(state_body)
            except Exception: state=[]
            if state_code==200 and len(state)==2 and all(item.get("state")=="RUNNING" for item in state) and all(f'video_ingest_camera_published_output_ready{{camera_id="{c}"}} 1' in text for c in ids) and all(f'camera_id="{c}"' in text for c in ids) and "video_ingest_camera_process_uptime_seconds" in text and "video_ingest_camera_process_cpu_utilization_ratio" in text: break
            time.sleep(1)
        expected={"immediate":["video_ingest_camera_process_running","video_ingest_camera_published_output_ready"],"after_processing":["video_ingest_camera_last_progress_timestamp_seconds"],"sampled":["video_ingest_camera_process_cpu_seconds_total","video_ingest_camera_process_cpu_utilization_ratio","video_ingest_camera_process_resident_memory_bytes","video_ingest_camera_process_uptime_seconds"],"failure_restart":["video_ingest_camera_process_restarts_total","video_ingest_camera_process_exits_total"],"recovery":["video_ingest_camera_recovery_in_progress","video_ingest_camera_recovery_successes_total","video_ingest_camera_recovery_duration_seconds_bucket","video_ingest_camera_recovery_duration_seconds_sum","video_ingest_camera_recovery_duration_seconds_count"]}
        actual_families=sorted(set(line.split()[2] for line in text.splitlines() if line.startswith("# HELP ")))
        actual_ids=sorted(set(x for line in text.splitlines() if "camera_id=" in line for x in [line.split('camera_id="',1)[1].split('"',1)[0]]))
        missing={phase:sorted(set(names)-set(actual_families)) for phase,names in expected.items()}
        family_types={line.split()[2]:line.split()[3] for line in text.splitlines() if line.startswith("# TYPE ")}
        actual_series={camera:sorted(set(line.split("{",1)[0] for line in text.splitlines() if f'camera_id="{camera}"' in line and not line.startswith("#"))) for camera in ids}
        required_base=expected["immediate"]+expected["after_processing"]+expected["sampled"]
        missing_per_camera={camera:sorted(set(required_base)-set(actual_series[camera])) for camera in ids}
        result["metric_comparison"]={"expected_families_by_lifecycle":expected,"actual_families":actual_families,"actual_family_types":family_types,"expected_camera_ids":ids,"actual_camera_ids":actual_ids,"actual_series_by_camera":actual_series,"missing_required_series_by_camera":missing_per_camera,"missing_families_by_phase":missing}
        result["pipeline_states"]=[{"camera_id":item.get("cameraId"),"state":item.get("state"),"pid_present":item.get("pid") is not None,"last_progress_present":item.get("lastProgressAtEpochMs") is not None} for item in state]
        mtx_logs=subprocess.check_output([*compose_args,"logs","--no-color","mediamtx"],stderr=subprocess.STDOUT,text=True,timeout=10)
        path_lines=[line for line in mtx_logs.splitlines() if "is reading from path" in line]
        (evidence_dir/"mediamtx-path-evidence.log").write_text("\n".join(path_lines)+"\n")
        result["mediamtx_paths"]={camera:any(camera in line for line in path_lines) for camera in ids}
        result["checks"]["two_camera_lifecycle"]="PASS" if not missing["immediate"] and all(camera in actual_ids for camera in ids) else "FAIL"
        required_gate=["video_ingest_camera_process_running","video_ingest_camera_published_output_ready","video_ingest_camera_last_progress_timestamp_seconds","video_ingest_camera_process_cpu_seconds_total","video_ingest_camera_process_cpu_utilization_ratio","video_ingest_camera_process_resident_memory_bytes","video_ingest_camera_process_uptime_seconds"]
        gate_missing=[name for name in required_gate if name not in actual_families]
        gate_ok=not gate_missing and all(camera in actual_ids for camera in ids) and len(state)==2 and all(item.get("state")=="RUNNING" and item.get("pid") is not None and item.get("lastProgressAtEpochMs") is not None for item in state) and all(result["mediamtx_paths"].values())
        result["missing_gate_families"]=gate_missing
        if args.agent_only:
            (evidence_dir/"raw-agent-metrics.txt").write_text(text)
            (evidence_dir/"pipeline-state.json").write_text(json.dumps(result["pipeline_states"],indent=2)+"\n")
            result["checks"]["agent_only_gate"]="PASS" if gate_ok else "FAIL"
            result["status"]="PASS_DIAGNOSTIC_GATE" if gate_ok else "FAIL"
            if not gate_ok: raise AssertionError("lifecycle/resource gate incomplete: "+", ".join(gate_missing))
            raise SystemExit(0)
        needed=["video_ingest_camera_process_running","video_ingest_camera_process_cpu_utilization_ratio","video_ingest_camera_process_resident_memory_bytes","video_ingest_camera_process_uptime_seconds","video_ingest_camera_last_progress_timestamp_seconds","video_ingest_camera_published_output_ready"]
        missing_required=[name for name in needed if name not in actual_families]
        if missing_required:
            (evidence_dir/"raw-agent-metrics.txt").write_text(text)
            (evidence_dir/"pipeline-state.json").write_bytes(request(base+"/v1/pipelines",token)[1])
            raise AssertionError("missing metric families: "+", ".join(missing_required))
        result["checks"]["two_camera_metric_families"]="PASS"
        result["camera_ids"]=ids
        prom=f"http://127.0.0.1:{ports['PROM_PORT']}"
        target=None
        for _ in range(30):
            target_code,target_body=request(prom+"/api/v1/targets")
            if target_code==200:
                target=json.loads(target_body)
                active=target.get("data",{}).get("activeTargets",[])
                if any(item.get("labels",{}).get("job")=="video-ingest-agent" and item.get("health")=="up" for item in active): break
            time.sleep(1)
        assert target and any(item.get("labels",{}).get("job")=="video-ingest-agent" and item.get("health")=="up" for item in target.get("data",{}).get("activeTargets",[])), f"authenticated scrape target not UP: {target}"
        result["checks"]["authenticated_prometheus_target_before_outage"]="PASS"
        agent_container=f"{project}-video-ingest-agent-1"
        pid_by_camera={item["camera_id"]: next(state_item["pid"] for state_item in state if state_item["cameraId"]==item["camera_id"]) for item in result["pipeline_states"]}
        resource_comparison={}
        for camera in ids:
            independent=container_proc(agent_container,pid_by_camera[camera])
            cpu=family_value(text,"video_ingest_camera_process_cpu_seconds_total",camera)
            rss=family_value(text,"video_ingest_camera_process_resident_memory_bytes",camera)
            uptime=family_value(text,"video_ingest_camera_process_uptime_seconds",camera)
            assert cpu is not None and rss is not None and uptime is not None
            assert abs(cpu-independent["cpu_seconds"]) <= 1/os.sysconf("SC_CLK_TCK") + .01
            assert rss == independent["rss_bytes"]
            resource_comparison[camera]={"metric_cpu_seconds":cpu,"proc_cpu_seconds":independent["cpu_seconds"],"metric_rss_bytes":int(rss),"proc_rss_bytes":independent["rss_bytes"],"metric_uptime_seconds":uptime,"pid":pid_by_camera[camera]}
        result["measurements"]["per_camera_resource_comparison"]=resource_comparison
        result["checks"]["resource_metrics_vs_proc"]="PASS"
        before_restarts={c:family_value(text,"video_ingest_camera_process_restarts_total",c) or 0 for c in ids}
        before_progress={c:family_value(text,"video_ingest_camera_last_progress_timestamp_seconds",c) for c in ids}
        run("stop","source-a")
        recovery_started=False
        for _ in range(35):
            text=metrics()
            recovery_started=family_value(text,"video_ingest_camera_recovery_in_progress",ids[0])==1
            if recovery_started: break
            time.sleep(1)
        assert recovery_started, "recovery state did not become active after source outage"
        outage_restarts=[]
        for _ in range(24):
            text=metrics(); current=family_value(text,"video_ingest_camera_process_restarts_total",ids[0]) or 0
            outage_restarts.append(current)
            assert family_value(text,"video_ingest_camera_recovery_in_progress",ids[1]) in (None,0)
            assert family_value(text,"video_ingest_camera_process_running",ids[1])==1
            assert family_value(text,"video_ingest_camera_published_output_ready",ids[1])==1
            time.sleep(1)
        assert max(outage_restarts)-before_restarts[ids[0]] >= 2, f"expected multiple restart attempts, saw {outage_restarts} from {before_restarts[ids[0]]}"
        assert family_value(text,"video_ingest_camera_recovery_in_progress",ids[0])==1
        mid_outage_restarts=max(outage_restarts)
        series_code,series_body=request(prom+"/api/v1/series?match%5B%5D=video_ingest_camera_process_running")
        assert series_code==200
        selected_ids={item.get("camera_id") for item in json.loads(series_body).get("data",[])}
        assert ids[0] in selected_ids, "camera selector source lost Agent camera UUID during output outage"
        assert family_value(text,"video_ingest_camera_published_output_ready",ids[0])==0
        result["checks"]["camera_selection_during_output_loss"]="PASS"
        run("start","source-a")
        for _ in range(60):
            text=metrics()
            if family_value(text,"video_ingest_camera_recovery_in_progress",ids[0])==0 and family_value(text,"video_ingest_camera_published_output_ready",ids[0])==1: break
            time.sleep(1)
        assert family_value(text,"video_ingest_camera_recovery_in_progress",ids[0])==0
        recovery_count=family_value(text,"video_ingest_camera_recovery_successes_total",ids[0])
        duration_count=family_value(text,"video_ingest_camera_recovery_duration_seconds_count",ids[0])
        duration_sum=family_value(text,"video_ingest_camera_recovery_duration_seconds_sum",ids[0])
        failure_ts=family_value(text,"video_ingest_camera_last_failure_timestamp_seconds",ids[0])
        recovery_ts=family_value(text,"video_ingest_camera_last_recovery_timestamp_seconds",ids[0])
        assert recovery_count and recovery_count>=1 and duration_count and duration_count>=1 and duration_sum and duration_sum>0
        assert failure_ts and recovery_ts and recovery_ts>=failure_ts
        assert (family_value(text,"video_ingest_camera_process_restarts_total",ids[0]) or 0)>=mid_outage_restarts
        assert (family_value(text,"video_ingest_camera_process_restarts_total",ids[1]) or 0)==before_restarts[ids[1]]
        assert before_progress[ids[1]] and family_value(text,"video_ingest_camera_last_progress_timestamp_seconds",ids[1])>=before_progress[ids[1]]
        result["measurements"]["recovery"]={"failure_timestamp":failure_ts,"recovery_timestamp":recovery_ts,"duration_sum_seconds":duration_sum,"duration_observations":duration_count,"successful_recoveries":recovery_count,"restart_count_before":before_restarts[ids[0]],"restart_count_during_outage":mid_outage_restarts,"restart_count_after":family_value(text,"video_ingest_camera_process_restarts_total",ids[0])}
        result["checks"]["multi_attempt_outage_recovery"]="PASS"
        # Verify exact Prometheus target and Grafana provisioned resources.
        for _ in range(30):
            try:
                target=request(prom+"/api/v1/targets")[1]
                if b'"health":"up"' in target: break
            except Exception: pass
            time.sleep(1)
        assert b'"job":"video-ingest-agent"' in target and b'"health":"up"' in target
        result["checks"]["prometheus_authenticated_scrape"]="PASS"
        gf=f"http://127.0.0.1:{ports['GRAFANA_PORT']}"
        dashboard_code,dashboard_body=request(gf+"/api/dashboards/uid/streaming-camera-telemetry")
        if dashboard_code==401:
            req=urllib.request.Request(gf+"/api/dashboards/uid/streaming-camera-telemetry",headers={"Authorization":"Basic "+base64.b64encode(("admin:"+grafana_password).encode()).decode()})
            with urllib.request.urlopen(req,timeout=10) as response: dashboard_code,dashboard_body=response.status,response.read()
        assert dashboard_code==200
        dashboard=json.loads(dashboard_body)
        result["checks"]["grafana_dashboard"]="PASS"
        expressions=[]
        for panel in dashboard["dashboard"]["panels"]:
            if panel.get("id",0)<42: continue
            for target in panel.get("targets",[]):
                expr=target.get("expr")
                if expr: expressions.append((panel["title"],expr))
        query_results=[]
        for title,expr in expressions:
            expr=expr.replace("${camera_id}",ids[0]).replace("$camera_id",ids[0]).replace("${tenant_id}",ids[0]).replace("$tenant_id",ids[0]).replace("$__rate_interval","30s").replace("$__range","15m")
            code,payload=grafana_query(gf,grafana_password,expr)
            status=payload.get("results",{}).get("A",{}).get("status")
            error=payload.get("results",{}).get("A",{}).get("error")
            assert code==200 and status!="error" and not error,(title,status,error)
            query_results.append({"panel":title,"status":"PASS","has_frames":bool(payload.get("results",{}).get("A",{}).get("frames"))})
        result["measurements"]["dashboard_query_results"]=query_results
        result["checks"]["all_dashboard_promql"]="PASS"
        missing_expr=f'verification_metric_that_is_not_exported{{camera_id="{ids[0]}"}}'
        empty_code,empty_payload=grafana_query(gf,grafana_password,missing_expr)
        empty_result=empty_payload.get("results",{}).get("A",{})
        frames=empty_result.get("frames",[])
        has_numeric_samples=any(any(value is not None for column in frame.get("data",{}).get("values",[]) for value in column)
                                for frame in frames
                                if any(field.get("type")=="number" for field in frame.get("schema",{}).get("fields",[])))
        result["measurements"]["missing_series_grafana_response"]={"http_status":empty_code,"query_status":empty_result.get("status"),"frame_count":len(frames),"has_numeric_samples":has_numeric_samples}
        assert empty_code==200 and not has_numeric_samples,empty_payload
        assert all(panel.get("fieldConfig",{}).get("defaults",{}).get("noValue")=="No data" for panel in dashboard["dashboard"]["panels"] if panel.get("id",0)>=42 and panel.get("type")!="row")
        result["checks"]["missing_measurement_no_data"]="PASS"
        container_stats=json.loads(subprocess.check_output(["docker","stats","--no-stream","--format","{{json .}}",agent_container],text=True))
        result["measurements"]["agent_container_absolute_usage"]={"cpu_percent":container_stats.get("CPUPerc"),"memory_usage":container_stats.get("MemUsage"),"memory_percent":container_stats.get("MemPerc"),"active_streams":2}
        result["measurements"]["incremental_telemetry_overhead"]="NOT MEASURED: no comparable non-telemetry baseline image/configuration"
        stop_code,_=request(base+f"/v1/pipelines/{ids[0]}",token,method="DELETE")
        assert stop_code==200
        after_stop=metrics()
        assert f'camera_id="{ids[0]}"' not in after_stop
        assert f'camera_id="{ids[1]}"' in after_stop and family_value(after_stop,"video_ingest_camera_process_running",ids[1])==1
        result["checks"]["explicit_stop_metric_cleanup"]="PASS"
        result["checks"]["cardinality_overflow"]="REUSED focused Rust test metrics::tests::camera_series_are_isolated_and_cardinality_overflow_is_fail_open; no mass FFmpeg launch"
        result["status"]="PASS"
    except Exception as error:
        result["status"]="FAIL"
        result["error_class"]=type(error).__name__
        result["error"]=str(error)[:400]
        try:
            if "base" in locals() and "token" in locals():
                _,raw=request(base+"/metrics",token)
                (evidence_dir/"raw-agent-metrics-failure.txt").write_bytes(raw)
                _,state_raw=request(base+"/v1/pipelines",token)
                (evidence_dir/"pipeline-state-failure.json").write_bytes(state_raw)
        except Exception: pass
        try:
            logs=subprocess.check_output([*compose_args,"logs","--no-color"],stderr=subprocess.STDOUT,text=True,timeout=15)
            (evidence_dir/"compose-diagnostics.log").write_text(logs)
        except Exception as log_error: result["diagnostic_capture"]="FAILED: "+type(log_error).__name__
        raise
    finally:
        keep_on_failure=os.environ.get("KEEP_ON_FAILURE")=="1" and result.get("status") not in ("PASS","PASS_DIAGNOSTIC_GATE")
        if not keep_on_failure:
          try: run("down","--remove-orphans")
          except Exception: pass
        temp.cleanup()
        result["finished_at"]=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        (evidence_dir/"runtime-evidence.json").write_text(json.dumps(result,indent=2)+"\n")
        print(evidence_dir)

if __name__=="__main__": main()
