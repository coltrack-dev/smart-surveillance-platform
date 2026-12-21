#!/usr/bin/env python3
"""One-shot, root-invoked systemd credential qualification using synthetic data."""
import errno
import grp
import json
import os
import pwd
import secrets
import shutil
import stat
import struct
import subprocess
import time
from pathlib import Path

PREFIX = "cc-a12-store-"
HOST_KEY_PATH = Path("/var/lib/systemd/credential.secret")
CREATED_USER = False
CREATED_DIRECTORY = False
UNITS = []
OUTPUTS = []
SECRETS = []
CLEANUP_ERRORS = []
UNIT_CLEANUP = []
DIRECTORY = None
SERVICE_USER = None


def run(label, args, *, input_data=None, timeout=25, retain_stdout=True):
    result = subprocess.run(args, input=input_data, capture_output=True, timeout=timeout)
    if retain_stdout:
        OUTPUTS.append(result.stdout)
    OUTPUTS.append(result.stderr)
    return result


def serialize_evidence_record(record):
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")


def parse_evidence_bytes(payload):
    result = json.loads(payload.decode("utf-8"))
    if not isinstance(result, dict):
        raise ValueError("evidence record must be a JSON object")
    return result


def read_evidence_file(path):
    return parse_evidence_bytes(Path(path).read_bytes())


def evidence_file_path(runtime_directory, stage):
    if stage not in (1, 2):
        raise ValueError("unexpected service invocation stage")
    return Path(runtime_directory) / ("check-" + str(stage) + ".json")


def write_evidence_file_atomic(path, record):
    path = Path(path)
    temporary = path.with_name("." + path.name + "." + str(os.getpid()) + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(serialize_evidence_record(record))
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def wait_for_evidence_file(path, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if Path(path).exists():
            return read_evidence_file(path)
        time.sleep(0.05)
    raise RuntimeError("timed out waiting for an atomic unit evidence file")


def inspect_unit_state(unit):
    result = subprocess.run(
        ["systemctl", "show", unit, "-p", "LoadState", "-p", "ActiveState", "-p", "SubState"],
        text=True, capture_output=True, timeout=10, check=False,
    )
    if result.returncode != 0:
        return {"LoadState": "unavailable"}
    return dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)


def unit_state_is_clean(state):
    return state.get("LoadState") == "not-found" or (
        state.get("LoadState") == "loaded"
        and state.get("ActiveState") == "inactive"
        and state.get("SubState") == "dead"
    )


def unrelated_probe_source():
    return """import json,os,sys
p=sys.argv[1]
result={"path_present":False,"effective_uid":os.geteuid(),"effective_gid":os.getegid()}
try:
    os.stat(p)
    result["path_present"]=True
    with open(p,"rb") as f:
        f.read(1)
    result["read"]="ALLOWED"
except PermissionError as e:
    result["read"]="DENIED_PERMISSION"
    result["errno"]=e.errno
except FileNotFoundError as e:
    result["read"]="PATH_ABSENT"
    result["errno"]=e.errno
print(json.dumps(result))
sys.exit(0 if result.get("read")=="DENIED_PERMISSION" else 3)
"""


def probe_unrelated_identity(pid, credential_path):
    nobody = pwd.getpwnam("nobody")
    probe_code = unrelated_probe_source()
    namespace_probe = run("credential_path_in_unit_namespace", [
        "nsenter", "--target", str(pid), "--mount", "--",
        "/usr/bin/python3", "-c",
        "import json,os,sys; p=sys.argv[1]; s=os.stat(p); "
        "print(json.dumps({'path_present':True,'uid':s.st_uid,'gid':s.st_gid}))",
        str(credential_path),
    ], timeout=10)
    if namespace_probe.returncode != 0:
        raise RuntimeError("root could not confirm credential path in unit mount namespace")
    path_state = json.loads(namespace_probe.stdout.decode().strip().splitlines()[-1])
    if not path_state.get("path_present"):
        raise RuntimeError("credential path is absent in unit mount namespace")

    read_probe = run("unrelated_identity_credential_read", [
        "nsenter", "--target", str(pid), "--mount", "--",
        "/usr/bin/setpriv", "--reuid", str(nobody.pw_uid), "--regid", str(nobody.pw_gid),
        "--clear-groups", "/usr/bin/python3", "-c", probe_code,
        str(credential_path),
    ], timeout=10)
    try:
        result = json.loads(read_probe.stdout.decode().strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        raise RuntimeError("unrelated identity probe returned no sanitized status") from None
    result["root_confirmed_path_present_in_same_mount_namespace"] = True
    result["unrelated_uid"] = nobody.pw_uid
    result["unrelated_gid"] = nobody.pw_gid
    result["denied"] = (read_probe.returncode == 0 and result.get("read") == "DENIED_PERMISSION"
                        and path_state.get("path_present") and result.get("effective_uid") == nobody.pw_uid
                        and result.get("effective_gid") == nobody.pw_gid)
    return result


def unit_child_source(runtime_directory):
    source = r'''import errno,grp,json,os,pathlib,pwd,stat,struct,time
runtime_directory=pathlib.Path(__RUNTIME_DIRECTORY__)
credential=pathlib.Path(os.environ["CREDENTIALS_DIRECTORY"])/"source-camera"
credential_bytes=credential.read_bytes()
payload=json.loads(credential_bytes)
assert len(payload["username"]) >= 20 and len(payload["password"]) >= 32
raw=open("/proc/self/cmdline","rb").read()+open("/proc/self/environ","rb").read()
assert all(value.encode() not in raw for value in (payload["username"],payload["password"]))

def acl(path, name):
    try:
        raw_acl=os.getxattr(path, name)
    except OSError as e:
        if e.errno in (errno.ENODATA, errno.ENOTSUP, errno.EOPNOTSUPP):
            return {"extended_acl":False,"entries":[],"effective_source":"mode_bits"}
        return {"extended_acl":None,"entries":[],"error_errno":e.errno}
    if len(raw_acl) < 4 or (len(raw_acl)-4) % 8:
        return {"extended_acl":True,"entries":[],"parse_error":True}
    version=struct.unpack_from("<I",raw_acl,0)[0]
    labels={1:"user_obj",2:"user",4:"group_obj",8:"group",16:"mask",32:"other"}
    entries=[]
    for offset in range(4,len(raw_acl),8):
        tag,perm,ident=struct.unpack_from("<HHI",raw_acl,offset)
        entries.append({"tag":labels.get(tag,"unknown"),"id":None if ident==0xffffffff else ident,
                        "permissions":"".join(c for bit,c in ((4,"r"),(2,"w"),(1,"x")) if perm & bit)})
    return {"extended_acl":True,"version":version,"entries":entries}

def metadata(path):
    s=path.stat()
    try: user=pwd.getpwuid(s.st_uid).pw_name
    except KeyError: user=None
    try: group=grp.getgrgid(s.st_gid).gr_name
    except KeyError: group=None
    return {"mode":oct(stat.S_IMODE(s.st_mode)),"uid":s.st_uid,"gid":s.st_gid,
            "user":user,"group":group,"access_acl":acl(path,"system.posix_acl_access"),
            "default_acl":acl(path,"system.posix_acl_default") if path.is_dir() else None}

def mount_info(path):
    target=os.path.realpath(path)
    candidates=[]
    with open("/proc/self/mountinfo",encoding="utf-8") as f:
        for line in f:
            fields=line.rstrip("\\n").split()
            try: split=fields.index("-")
            except ValueError: continue
            mountpoint=fields[4].replace("\\040"," ").replace("\\011","\\t").replace("\\134","\\")
            if target==mountpoint or target.startswith(mountpoint.rstrip("/")+"/"):
                candidates.append((len(mountpoint),mountpoint,fields,split))
    if not candidates: return {"found":False}
    _,mountpoint,fields,split=max(candidates,key=lambda item:item[0])
    mount_options=fields[5].split(",")
    super_options=fields[split+3].split(",")
    return {"found":True,"mountpoint":mountpoint,"mount_options":mount_options,
            "filesystem":fields[split+1],"super_options":super_options,
            "mount_read_only":"ro" in mount_options,"superblock_read_only":"ro" in super_options}

record={"status":"CREDENTIAL_ACCESS_OBSERVED","stage":None,"pid":os.getpid(),
        "mount_namespace":os.readlink("/proc/self/ns/mnt"),"credential_path":str(credential),
        "credential_directory":str(credential.parent),"credential_file":metadata(credential),
        "credential_directory_metadata":metadata(credential.parent),
        "credential_mount":mount_info(credential),"argv_environment_clean":True,
        "service_read_attempted":True,"service_read_succeeded":True}
record["service_uid"]=os.getuid()
record["service_gid"]=os.getgid()
record["service_read_succeeded"]=credential_bytes==json.dumps(payload,separators=(",", ":")).encode()
try:
    record["service_write_open_attempted"]=True
    fd=os.open(credential,os.O_WRONLY|os.O_APPEND)
    try:
        os.write(fd,b"\\x00")
        record["service_write_syscall_attempted"]=True
    finally:
        os.close(fd)
    record["service_write_denied"]=False
    record["service_write_result"]="WRITE_ALLOWED_TEST_CREDENTIAL_MODIFIED"
except OSError as e:
    record["service_write_denied"]=True
    record["service_write_syscall_attempted"]=False
    record["service_write_result"]="DENIED"
    record["service_write_errno"]=e.errno

record["stage"]=2 if (runtime_directory/"check-1.json").exists() else 1
result_path=runtime_directory/("check-"+str(record["stage"])+".json")
temporary=result_path.with_name("."+result_path.name+"."+str(os.getpid())+".tmp")
fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
with os.fdopen(fd,"wb") as f:
    f.write(json.dumps(record,sort_keys=True,separators=(",", ":")).encode("utf-8"))
    f.flush(); os.fsync(f.fileno())
os.replace(temporary,result_path)
while not (runtime_directory/("continue-"+str(record["stage"]))).exists():
    time.sleep(0.05)
'''
    return source.replace("__RUNTIME_DIRECTORY__", json.dumps(runtime_directory))


def run_unit(unit_name, credential_file):
    runtime_name = unit_name + "-runtime"
    runtime_directory = "/run/" + runtime_name
    first_result = evidence_file_path(runtime_directory, 1)
    second_result = evidence_file_path(runtime_directory, 2)
    child = unit_child_source(runtime_directory)
    UNITS.append(unit_name)
    result = run("systemd_run", [
        "systemd-run", "--unit=" + unit_name,
        "--property=User=" + SERVICE_USER,
        "--property=RemainAfterExit=yes", "--property=RuntimeDirectory=" + runtime_name,
        "--property=RuntimeDirectoryPreserve=restart",
        "--property=NoNewPrivileges=yes", "--property=PrivateTmp=yes",
        "--property=ProtectSystem=strict", "--property=ProtectHome=yes",
        "--property=UMask=0077",
        "--property=LoadCredentialEncrypted=source-camera:" + str(credential_file),
        "/usr/bin/python3", "-c", child,
    ])
    if result.returncode != 0:
        raise RuntimeError("systemd unit failed: " + unit_name)

    first = wait_for_evidence_file(first_result)
    first_probe = probe_unrelated_identity(first["pid"], first["credential_path"])
    Path("/run/" + runtime_name + "/continue-1").touch()

    restarted = run("systemctl_restart", ["systemctl", "restart", unit_name], timeout=20)
    if restarted.returncode != 0:
        raise RuntimeError("same systemd unit restart failed")
    second = wait_for_evidence_file(second_result)
    if first.get("stage") != 1 or second.get("stage") != 2:
        raise RuntimeError("evidence files did not show one initial start and one restart")
    second_probe = probe_unrelated_identity(second["pid"], second["credential_path"])
    Path("/run/" + runtime_name + "/continue-2").touch()

    stopped = run("systemctl_stop", ["systemctl", "stop", unit_name], timeout=20)
    if stopped.returncode != 0:
        raise RuntimeError("temporary service did not stop after access probes")
    journal = run("unit_journal", ["journalctl", "--no-pager", "--output=cat", "--unit", unit_name], timeout=15)
    if journal.returncode != 0:
        raise RuntimeError("temporary unit journal could not be scanned")
    access = {"unrelated_identity_attempts": [first_probe, second_probe]}
    return [first, second], access


def cleanup():
    for unit in UNITS:
        state = inspect_unit_state(unit)
        if state.get("LoadState") == "not-found":
            UNIT_CLEANUP.append({"unit": unit, "initial_state": state, "disposition": "ALREADY_UNLOADED"})
            continue
        if unit_state_is_clean(state):
            UNIT_CLEANUP.append({"unit": unit, "initial_state": state, "disposition": "ALREADY_INACTIVE"})
            continue
        try:
            stop_result = subprocess.run(["systemctl", "stop", unit], stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, timeout=10, check=False)
        except Exception:
            stop_result = None
        after_stop = inspect_unit_state(unit)
        if not unit_state_is_clean(after_stop):
            CLEANUP_ERRORS.append("unit_stop")
            UNIT_CLEANUP.append({"unit": unit, "initial_state": state, "stop_returncode": None if stop_result is None else stop_result.returncode, "final_state": after_stop, "disposition": "STOP_FAILED"})
            continue
        UNIT_CLEANUP.append({"unit": unit, "initial_state": state, "stop_returncode": None if stop_result is None else stop_result.returncode, "final_state": after_stop, "disposition": "STOPPED_OR_UNLOADED"})
        if after_stop.get("LoadState") == "not-found":
            continue
        try:
            reset = subprocess.run(["systemctl", "reset-failed", unit], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=10, check=False)
            if reset.returncode != 0 and not unit_state_is_clean(inspect_unit_state(unit)):
                CLEANUP_ERRORS.append("unit_reset_failed")
        except Exception:
            if not unit_state_is_clean(inspect_unit_state(unit)):
                CLEANUP_ERRORS.append("unit_reset_failed")
    if CREATED_USER and SERVICE_USER:
        try:
            result = subprocess.run(["userdel", SERVICE_USER], stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=10, check=False)
            if result.returncode != 0:
                CLEANUP_ERRORS.append("user_remove")
        except Exception:
            CLEANUP_ERRORS.append("user_remove")
    if CREATED_DIRECTORY and DIRECTORY:
        try:
            shutil.rmtree(DIRECTORY)
        except Exception:
            CLEANUP_ERRORS.append("credential_directory_remove")


def main():
    global CREATED_USER, CREATED_DIRECTORY, DIRECTORY, SERVICE_USER
    if os.geteuid() != 0:
        print(json.dumps({"status": "BLOCKED", "reason": "run once with sudo"}, sort_keys=True))
        return 2

    started = time.monotonic()
    host_key_existed_before = HOST_KEY_PATH.is_file()
    suffix = secrets.token_hex(6)
    SERVICE_USER = PREFIX + suffix
    DIRECTORY = Path("/var/lib") / (PREFIX + suffix)
    unit_base = PREFIX + suffix
    pre_cleanup_pass = False
    runtime_dirs = []
    outcome = {"status": "FAIL", "test_identity": "temporary non-login system user",
               "systemd_version": subprocess.check_output(["systemd-creds", "--version"], text=True).splitlines()[0],
               "storage_directory_mode": None, "encrypted_file_mode": None,
               "host_key_ciphertext_only": False, "LoadCredentialEncrypted_first_start": False,
               "LoadCredentialEncrypted_restart": False, "service_argv_clean": False,
               "service_environment_clean": False, "unit_journal_scanned": False,
               "diagnostics_secret_free": False, "service_shell_nologin": False,
               "service_user_denied_ciphertext_access": False,
               "service_read_attempted": False, "service_read_succeeded": False,
               "service_write_open_attempted": False, "service_write_denied": False,
               "acl_evidence_complete": False, "mount_evidence_complete": False,
               "unrelated_uid_read_denied_while_available": False,
               "host_key_existed_before_test": host_key_existed_before,
               "host_key_exists_after_test": False, "host_key_created_during_test": False,
               "runtime_paths_collected": False, "runtime_access_checks": [],
               "cleanup_errors": [], "unit_cleanup": [], "units_inactive_after_cleanup": False,
               "runtime_credential_directory_removed_after_exit": False,
               "cleanup_complete": False}

    try:
        add_user = run("useradd", ["useradd", "--system", "--no-create-home", "--home-dir", "/nonexistent",
                                   "--shell", "/usr/sbin/nologin", SERVICE_USER])
        if add_user.returncode != 0:
            raise RuntimeError("temporary service identity could not be created")
        CREATED_USER = True
        DIRECTORY.mkdir(mode=0o700)
        CREATED_DIRECTORY = True
        os.chown(DIRECTORY, 0, 0)
        os.chmod(DIRECTORY, 0o700)
        encrypted_path = DIRECTORY / "camera-source.cred"

        credential = {"camera": "synthetic-camera-a12", "username": secrets.token_urlsafe(24),
                      "password": secrets.token_urlsafe(36)}
        plaintext = json.dumps(credential, separators=(",", ":")).encode()
        SECRETS.extend([credential["username"], credential["password"]])
        encrypted = run("systemd_creds_encrypt", ["systemd-creds", "encrypt", "--with-key=host",
                     "--name=source-camera", "-", "-"], input_data=plaintext)
        if encrypted.returncode != 0 or not encrypted.stdout:
            raise RuntimeError("systemd-creds encryption failed")
        fd = os.open(encrypted_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as output:
            output.write(encrypted.stdout)
        os.chown(encrypted_path, 0, 0)
        os.chmod(encrypted_path, 0o600)

        decrypted = run("systemd_creds_decrypt", ["systemd-creds", "decrypt", "--name=source-camera",
                       str(encrypted_path), "-"], timeout=15, retain_stdout=False)
        if decrypted.returncode != 0 or decrypted.stdout != plaintext:
            raise RuntimeError("host-key decryption did not reproduce synthetic fixture")
        if any(value.encode() in encrypted.stdout for value in SECRETS):
            raise RuntimeError("plaintext appeared in durable encrypted file")

        outcome["storage_directory_mode"] = oct(stat.S_IMODE(DIRECTORY.stat().st_mode))
        outcome["encrypted_file_mode"] = oct(stat.S_IMODE(encrypted_path.stat().st_mode))
        outcome["host_key_ciphertext_only"] = True
        outcome["storage_owner"] = "root:root"
        passwd_fields = subprocess.check_output(["getent", "passwd", SERVICE_USER], text=True).strip().split(":")
        outcome["service_shell_nologin"] = passwd_fields[-1] == "/usr/sbin/nologin"

        service_read = run("service_user_ciphertext_read", ["runuser", "-u", SERVICE_USER, "--", "cat", str(encrypted_path)], timeout=10)
        outcome["service_user_denied_ciphertext_access"] = service_read.returncode != 0 and not service_read.stdout

        starts, access = run_unit(unit_base + "-service", encrypted_path)
        runtime_dirs = [record["credential_directory"] for record in starts]
        outcome["runtime_access_checks"] = access["unrelated_identity_attempts"]
        outcome["LoadCredentialEncrypted_first_start"] = starts[0]["status"] == "CREDENTIAL_ACCESS_OBSERVED"
        outcome["LoadCredentialEncrypted_restart"] = starts[1]["status"] == "CREDENTIAL_ACCESS_OBSERVED"
        outcome["service_argv_clean"] = all(record["argv_environment_clean"] for record in starts)
        outcome["service_environment_clean"] = all(record["argv_environment_clean"] for record in starts)
        outcome["service_read_attempted"] = all(record["service_read_attempted"] for record in starts)
        outcome["service_read_succeeded"] = all(record["service_read_succeeded"] for record in starts)
        outcome["service_write_open_attempted"] = all(record["service_write_open_attempted"] for record in starts)
        outcome["service_write_denied"] = all(record["service_write_denied"] for record in starts)
        outcome["unrelated_uid_read_denied_while_available"] = all(probe["denied"] for probe in access["unrelated_identity_attempts"])
        outcome["path_present_in_unit_namespace_for_unrelated_probes"] = all(
            probe["root_confirmed_path_present_in_same_mount_namespace"] for probe in access["unrelated_identity_attempts"]
        )
        outcome["runtime_credentials"] = [{
            "credential_path": record["credential_path"],
            "credential_directory": record["credential_directory"],
            "file_mode": record["credential_file"]["mode"],
            "file_uid": record["credential_file"]["uid"],
            "file_gid": record["credential_file"]["gid"],
            "file_user": record["credential_file"]["user"],
            "file_group": record["credential_file"]["group"],
            "file_acl": record["credential_file"]["access_acl"],
            "directory_mode": record["credential_directory_metadata"]["mode"],
            "directory_uid": record["credential_directory_metadata"]["uid"],
            "directory_gid": record["credential_directory_metadata"]["gid"],
            "directory_user": record["credential_directory_metadata"]["user"],
            "directory_group": record["credential_directory_metadata"]["group"],
            "directory_acl": record["credential_directory_metadata"]["access_acl"],
            "default_directory_acl": record["credential_directory_metadata"]["default_acl"],
            "mount_namespace": record["mount_namespace"],
            "credential_mount": record["credential_mount"],
            "service_uid": record["service_uid"],
            "service_gid": record["service_gid"],
            "service_read_succeeded": record["service_read_succeeded"],
            "service_write_result": record["service_write_result"],
            "service_write_errno": record.get("service_write_errno"),
            "service_write_open_attempted": record.get("service_write_open_attempted"),
            "service_write_syscall_attempted": record.get("service_write_syscall_attempted"),
        } for record in starts]
        outcome["acl_evidence_complete"] = all(
            metadata[name] is None or metadata[name].get("extended_acl") is not None
            for record in starts
            for metadata in (record["credential_file"], record["credential_directory_metadata"])
            for name in ("access_acl", "default_acl")
        )
        outcome["mount_evidence_complete"] = all(
            record["credential_mount"].get("found") is True
            and isinstance(record["credential_mount"].get("mount_read_only"), bool)
            and isinstance(record["credential_mount"].get("superblock_read_only"), bool)
            for record in starts
        )
        outcome["unit_journal_scanned"] = True
        outcome["synthetic_values"] = len(SECRETS)
        matches = sum(1 for value in SECRETS for blob in OUTPUTS if value.encode() in blob)
        outcome["exact_secret_matches_in_diagnostics"] = matches
        outcome["diagnostics_secret_free"] = matches == 0
        outcome["elapsed_seconds"] = round(time.monotonic() - started, 3)
        required = [outcome["storage_directory_mode"] == "0o700", outcome["encrypted_file_mode"] == "0o600",
                    outcome["host_key_ciphertext_only"], outcome["LoadCredentialEncrypted_first_start"],
                    outcome["LoadCredentialEncrypted_restart"], outcome["service_argv_clean"],
                    outcome["service_environment_clean"], outcome["service_shell_nologin"],
                    outcome["service_user_denied_ciphertext_access"], outcome["service_read_succeeded"],
                    outcome["service_read_attempted"], outcome["service_write_open_attempted"],
                    outcome["service_write_denied"], outcome["unrelated_uid_read_denied_while_available"],
                    outcome["acl_evidence_complete"], outcome["mount_evidence_complete"],
                    outcome["path_present_in_unit_namespace_for_unrelated_probes"],
                    outcome["unit_journal_scanned"], outcome["diagnostics_secret_free"]]
        pre_cleanup_pass = all(required)
    except Exception as exc:
        outcome["failure_type"] = type(exc).__name__
        outcome["failure_reason"] = str(exc)[:160]
        outcome["diagnostics_secret_free"] = not any(value.encode() in blob for value in SECRETS for blob in OUTPUTS)
    finally:
        cleanup()
        outcome["units_inactive_after_cleanup"] = all(
            unit_state_is_clean(inspect_unit_state(unit))
            for unit in UNITS
        )
        outcome["host_key_exists_after_test"] = HOST_KEY_PATH.is_file()
        outcome["host_key_created_during_test"] = not host_key_existed_before and outcome["host_key_exists_after_test"]
        outcome["runtime_paths_collected"] = len(runtime_dirs) == 2 and all(
            isinstance(path, str) and Path(path).is_absolute() for path in runtime_dirs
        )
        outcome["runtime_credential_directory_removed_after_exit"] = outcome["runtime_paths_collected"] and all(
            not Path(path).exists() for path in runtime_dirs
        )
        outcome["cleanup_complete"] = (not CREATED_USER or subprocess.run(["id", SERVICE_USER],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False).returncode != 0) and (not DIRECTORY or not DIRECTORY.exists()) and outcome["units_inactive_after_cleanup"]
        outcome["cleanup_errors"] = list(CLEANUP_ERRORS)
        outcome["unit_cleanup"] = list(UNIT_CLEANUP)
        outcome["cleanup_complete"] = outcome["cleanup_complete"] and not CLEANUP_ERRORS
        outcome["status"] = "PASS" if pre_cleanup_pass and outcome["runtime_paths_collected"] and outcome["runtime_credential_directory_removed_after_exit"] and outcome["cleanup_complete"] else "FAIL"

    print(json.dumps(outcome, sort_keys=True))
    return 0 if outcome["status"] == "PASS" and outcome["cleanup_complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
