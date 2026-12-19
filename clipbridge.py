#!/usr/bin/env python3
"""clipbridge - sync the text clipboard between this Mac and an Ubuntu
Wayland machine over SSH.

macOS side: pbpaste / pbcopy
Ubuntu side: wl-paste / wl-copy (via ssh), with XDG_RUNTIME_DIR and
WAYLAND_DISPLAY set explicitly because ssh is not a Wayland session.

Loop protection: the daemon remembers the last content hash it observed on
each side.  When it writes a value to the other side it records that hash as
already seen there, so the value never bounces back.  On startup the current
content of both sides is taken as the baseline (not pushed).

Only one instance runs (flock on clipbridge.lock).
"""

import base64
import fcntl
import hashlib
import os
import subprocess
import sys
import time
from datetime import datetime

REMOTE = os.environ.get("CLIPBRIDGE_REMOTE") or "my-ubuntu"
POLL_INTERVAL = float(os.environ.get("CLIPBRIDGE_POLL", "0.6"))
MAX_BYTES = int(os.environ.get("CLIPBRIDGE_MAX_BYTES", str(1024 * 1024)))
REMOTE_ENV = "XDG_RUNTIME_DIR=/run/user/1000 WAYLAND_DISPLAY=wayland-0"

BASE = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(BASE, "clipbridge.log")
LOCK_FILE = os.path.join(BASE, "clipbridge.lock")
SSH_CONTROL = os.path.join(BASE, "ssh-control.sock")

SSH_BASE = [
    "ssh",
    "-o", "BatchMode=yes",
    "-o", "ConnectTimeout=5",
    "-o", "ControlMaster=auto",
    "-o", f"ControlPath={SSH_CONTROL}",
    "-o", "ControlPersist=120",
    REMOTE,
]

# Remote read: print base64 of the clipboard text.  rc 0 = text, rc 1/124 =
# no text selection / timeout -> treat as empty.  rc 255 = ssh failure.
REMOTE_READ_CMD = (
    f"export {REMOTE_ENV}; "
    "bash -c 'set -o pipefail; timeout 3 wl-paste --no-newline --type text/plain | base64 -w0'"
)

# Remote write: stdin is base64 of the text.  Decode to a temp file (so ssh
# stdin is fully consumed by base64, not inherited by the wl-copy daemon),
# then let wl-copy fork its selection-owning daemon with all ssh pipes
# redirected.  We never scan-and-kill all wl-copy processes: the previous
# owner normally exits on its own once it loses the Wayland selection.  As a
# fallback we clean up only processes this tool started, identified by the
# CLIPBRIDGE_OWNER marker in their environment (re-checked right before the
# kill).  Other wl-copy owners, including primary-selection ones, are left
# untouched.
REMOTE_WRITE_CMD = (
    f"export {REMOTE_ENV}; "
    'f=$(mktemp /tmp/clipbridge.XXXXXX) || exit 1; '
    'base64 -d > "$f" || { rm -f "$f"; exit 1; }; '
    "marker=CLIPBRIDGE_OWNER=clipbridge; "
    'marked() { pgrep -x wl-copy 2>/dev/null | while read -r p; do '
    'tr \'\\0\' \'\\n\' < "/proc/$p/environ" 2>/dev/null '
    '| grep -qx "$marker" && echo "$p"; done; }; '
    "old=$(marked); "
    'CLIPBRIDGE_OWNER=clipbridge wl-copy --type text/plain < "$f" >/dev/null 2>&1; '
    'rc=$?; rm -f "$f"; [ "$rc" -eq 0 ] || exit "$rc"; '
    'sleep 0.2; '
    'for p in $old; do '
    '[ "$(cat "/proc/$p/comm" 2>/dev/null)" = wl-copy ] || continue; '
    'tr \'\\0\' \'\\n\' < "/proc/$p/environ" 2>/dev/null '
    '| grep -qx "$marker" || continue; '
    'kill "$p" 2>/dev/null || true; '
    'done; '
    "exit 0"
)


def log(msg):
    line = "%s %s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 1_000_000:
            os.replace(LOG_FILE, LOG_FILE + ".1")
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass
    # Visible when run in a terminal; launchd sends it to the .out/.err logs.
    try:
        sys.stdout.write(line)
        sys.stdout.flush()
    except OSError:
        pass


_last_logged = {}


def log_throttled(key, msg, every=30.0):
    now = time.monotonic()
    if now - _last_logged.get(key, -1e9) >= every:
        _last_logged[key] = now
        log(msg)


def run(cmd, input_bytes=None, timeout=8):
    try:
        p = subprocess.run(
            cmd,
            input=input_bytes,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return None, b"", b"timeout"
    except OSError as e:
        return None, b"", str(e).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()[:16]


def read_mac():
    rc, out, err = run(["/usr/bin/pbpaste"], timeout=3)
    if rc != 0:
        return None, "pbpaste rc=%s" % rc
    return out, None


def read_remote():
    rc, out, err = run(SSH_BASE + [REMOTE_READ_CMD], timeout=8)
    if rc is None:
        return None, "ssh timeout"
    if rc == 0:
        try:
            return base64.b64decode(out, validate=False), None
        except Exception as e:  # noqa: BLE001
            return None, "bad base64: %s" % e
    if rc in (1, 124):
        # No text selection (or wl-paste timed out with empty clipboard).
        return b"", None
    return None, "ssh rc=%s" % rc


def write_mac(data):
    rc, out, err = run(["/usr/bin/pbcopy"], input_bytes=data, timeout=3)
    return rc == 0


def write_remote(data):
    b64 = base64.b64encode(data)
    rc, out, err = run(SSH_BASE + [REMOTE_WRITE_CMD], input_bytes=b64, timeout=12)
    return rc == 0


def syncable(data):
    return 0 < len(data) <= MAX_BYTES


def main():
    lock = open(LOCK_FILE, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        # Another instance is already running.
        return 0

    log("clipbridge starting (remote=%s poll=%.2fs)" % (REMOTE, POLL_INTERVAL))

    last = {"mac": None, "remote": None}
    init = {"mac": False, "remote": False}

    while True:
        mac_data, mac_err = read_mac()
        rem_data, rem_err = read_remote()

        mac_ok = mac_data is not None
        rem_ok = rem_data is not None

        if not mac_ok:
            log_throttled("mac_err", "clipbridge: mac read error: %s" % mac_err)
        if not rem_ok:
            log_throttled("rem_err", "clipbridge: ubuntu read error: %s" % rem_err)

        # Establish baseline on first successful read of each side.
        if mac_ok and not init["mac"]:
            init["mac"] = True
            last["mac"] = digest(mac_data)
            log("baseline mac len=%d hash=%s" % (len(mac_data), last["mac"]))
        if rem_ok and not init["remote"]:
            init["remote"] = True
            last["remote"] = digest(rem_data)
            log("baseline ubuntu len=%d hash=%s" % (len(rem_data), last["remote"]))

        mac_hash = digest(mac_data) if mac_ok else None
        rem_hash = digest(rem_data) if rem_ok else None

        mac_changed = mac_ok and init["mac"] and mac_hash != last["mac"]
        rem_changed = rem_ok and init["remote"] and rem_hash != last["remote"]

        if mac_changed:
            if not syncable(mac_data):
                last["mac"] = mac_hash
                log("skip mac -> ubuntu len=%d (empty or too large)" % len(mac_data))
            elif last["remote"] == mac_hash:
                last["mac"] = mac_hash
                log("mac change already matches ubuntu hash=%s" % mac_hash)
            elif write_remote(mac_data):
                last["mac"] = mac_hash
                last["remote"] = mac_hash
                log("synced mac -> ubuntu len=%d hash=%s" % (len(mac_data), mac_hash))
            else:
                # Leave last['mac'] unchanged so the push is retried next poll.
                log_throttled("mac_push", "ERROR push mac -> ubuntu failed len=%d" % len(mac_data))
            # Ignore this cycle's ubuntu snapshot: mac wins when both sides
            # changed in the same poll.
            rem_changed = False

        elif rem_changed:
            if not syncable(rem_data):
                last["remote"] = rem_hash
                log("skip ubuntu -> mac len=%d (empty or too large)" % len(rem_data))
            elif last["mac"] == rem_hash:
                last["remote"] = rem_hash
                log("ubuntu change already matches mac hash=%s" % rem_hash)
            elif write_mac(rem_data):
                last["remote"] = rem_hash
                last["mac"] = rem_hash
                log("synced ubuntu -> mac len=%d hash=%s" % (len(rem_data), rem_hash))
            else:
                # Leave last['remote'] unchanged so the push is retried.
                log_throttled("rem_push", "ERROR push ubuntu -> mac failed len=%d" % len(rem_data))

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
