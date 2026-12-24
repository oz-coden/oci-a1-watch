"""One scheduled OCI launch attempt. State belongs to a single target."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from urllib import request

STATE = Path(".watch.json")
SHAPE = "VM.Standard.A1.Flex"


def log(message):
    print(datetime.now(timezone.utc).isoformat(timespec="seconds"), message, flush=True)


def save(state):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf8")
    os.replace(tmp, STATE)


def config():
    values = {}
    for line in Path("config.env").read_text(encoding="utf8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("'").strip('"')
    for key in ("COMPARTMENT_ID", "AVAILABILITY_DOMAIN", "SUBNET_ID", "IMAGE_ID",
                "SSH_PUBLIC_KEY_FILE", "INSTANCE_NAME"):
        if not values.get("OCI_" + key) or "REPLACE_ME" in values["OCI_" + key]:
            raise ValueError(key)
    url = values.get("DISCORD_WEBHOOK_URL", "")
    if url and not re.fullmatch(r"https://discord\.com/api/webhooks/[0-9]+/[\w.-]+", url):
        raise ValueError("webhook")
    return values


class ApiError(Exception):
    pass


def oci(*args):
    proc = subprocess.run(["oci", *args, "--output", "json", "--no-retry"],
                          capture_output=True, text=True, timeout=120)
    if proc.returncode:
        raise ApiError(proc.stderr or proc.stdout)
    return json.loads(proc.stdout)["data"]


def notify(url, message):
    body = json.dumps({"content": message, "allowed_mentions": {"parse": []}}).encode()
    req = request.Request(url + "?wait=true", data=body,
                          headers={"Content-Type": "application/json",
                                   "User-Agent": "oci-a1-watch/1"})
    with request.urlopen(req, timeout=15) as response:
        if response.status != 200:
            raise RuntimeError("Webhook")


def finish(state, url):
    save(state)
    log(state["message"])
    if state["phase"] == "pending":
        try:
            notify(url, state["message"])
        except Exception:
            log("Webhook failed; retry notification only next run.")
            return 1
        state["phase"] = "done"
        save(state)
    return 0


def attempt(c, state):
    url = c.get("DISCORD_WEBHOOK_URL", "")
    name = c["OCI_INSTANCE_NAME"]
    compartment = c["OCI_COMPARTMENT_ID"]
    cpu, ram, boot = (int(c[k]) for k in ("OCI_OCPUS", "OCI_MEMORY_GB", "OCI_BOOT_GB"))
    if not (1 <= cpu <= 2 and 1 <= ram <= 12 and 50 <= boot <= 100):
        raise ValueError("limits")
    key = Path(c["OCI_SSH_PUBLIC_KEY_FILE"]).expanduser()
    if not key.read_text().strip().startswith(("ssh-rsa ", "ssh-ed25519 ", "ecdsa-sha2-")):
        raise ValueError("public key")
    items = oci("compute", "instance", "list", "--compartment-id", compartment, "--all")
    used_cpu = used_mem = 0
    for vm in items:
        if vm["lifecycle-state"] == "TERMINATED":
            continue
        if vm["display-name"] == name:
            log("Instance already exists: " + vm["lifecycle-state"])
            return 0
        if vm["shape"] == SHAPE:
            used_cpu += float(vm["shape-config"]["ocpus"])
            used_mem += float(vm["shape-config"]["memory-in-gbs"])
    if used_cpu + cpu > 2 or used_mem + ram > 12:
        log("Compartment A1 limit guard triggered.")
        return 1
    log(f"Target {name}: {cpu} OCPU / {ram} GB RAM / {boot} GB boot")
    if c.get("DRY_RUN") != "0":
        log("DRY_RUN: creation disabled")
        return 0
    cmd = ["compute", "instance", "launch", "--availability-domain", c["OCI_AVAILABILITY_DOMAIN"],
           "--compartment-id", compartment, "--subnet-id", c["OCI_SUBNET_ID"],
           "--image-id", c["OCI_IMAGE_ID"], "--shape", SHAPE, "--shape-config",
           json.dumps({"ocpus": cpu, "memoryInGBs": ram}), "--display-name", name,
           "--boot-volume-size-in-gbs", str(boot), "--ssh-authorized-keys-file", str(key)]
    log("Attempting A1 Flex launch")
    save({"phase": "uncertain"})
    vm = oci(*cmd)
    msg = f"OCI A1 作成要求受理: {name} ({cpu} OCPU / {ram} GB) {vm['lifecycle-state']}"
    return finish({"phase": "pending" if url else "done", "message": msg}, url)


def check_image():
    c = config()
    image = oci("compute", "image", "get", "--image-id", c["OCI_IMAGE_ID"])
    images = oci("compute", "image", "list", "--compartment-id", c["OCI_COMPARTMENT_ID"],
                 "--shape", SHAPE, "--operating-system", image["operating-system"],
                 "--operating-system-version", image["operating-system-version"],
                 "--sort-by", "TIMECREATED", "--sort-order", "DESC", "--all")
    print("Configured:", image["display-name"])
    if images:
        print("Latest candidate:", images[0]["display-name"], images[0]["id"])
    return 0


def run(mode):
    if mode == "image":
        return check_image()
    state = json.loads(STATE.read_text()) if STATE.exists() else {"phase": "ready"}
    if mode == "status":
        if Path("watch.log").exists():
            with open("watch.log", errors="replace") as lines:
                print("Launch attempts in watch.log:", sum("Attempting A1 Flex launch" in line for line in lines))
        print(json.dumps(state, ensure_ascii=False, indent=2))
        return 0
    if state["phase"] == "pending":
        return finish(state, config()["DISCORD_WEBHOOK_URL"])
    if state["phase"] == "done":
        return 0
    if state["phase"] == "uncertain":
        log("Launch outcome unknown. Check OCI before clearing .watch.json.")
        return 1
    if state["phase"] != "ready":
        raise ValueError("phase")
    if time.time() < state.get("after", 0):
        return 0
    try:
        return attempt(config(), state)
    except ApiError as exc:
        error = str(exc).lower()
        if "out of host capacity" in error or "outofhostcapacity" in error:
            save({"phase": "ready"})
            log("No host capacity; will try next scheduled run.")
            return 0
        if "toomanyrequests" in error or re.search(r'"status"\s*:\s*429\b', error):
            delay = min(21600, 2 * state.get("delay", 900))
            save({"phase": "ready", "after": time.time() + delay, "delay": delay})
            log(f"429: cooldown {delay}s")
            return 1
        code = re.search(r'"code"\s*:\s*"([A-Za-z0-9._-]+)"', str(exc))
        log("OCI error: " + (code[1] if code else "unknown") + ". Check --status.")
        return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--check-image", action="store_true")
    try:
        args = parser.parse_args()
        sys.exit(run("status" if args.status else "image" if args.check_image else "run"))
    except Exception as exc:
        log(type(exc).__name__ + ": check config, CLI and --status before retrying.")
        sys.exit(1)
