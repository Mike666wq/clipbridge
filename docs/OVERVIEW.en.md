# clipbridge — Overview (English)

`clipbridge` is a small daemon that keeps the **plain-text clipboard** in sync in both directions between a **macOS** host and an **Ubuntu GNOME Wayland** machine over SSH.

- No service or `sudo` is needed on the Ubuntu side.
- No listening ports, no cloud dependency, no system configuration changes.
- Uses only tools that ship with (or are in the standard repos of) each OS: `pbpaste` / `pbcopy` on macOS and `wl-clipboard` (`wl-paste` / `wl-copy`) on Ubuntu.

> Chinese usage guide: [USAGE.zh-CN.md](USAGE.zh-CN.md).

## Scope and limitations

**Supported**

- Bidirectional sync of plain text (`text/plain`) clipboards: macOS → Ubuntu and Ubuntu → macOS.
- Loop protection: text written to the other side is not bounced back.
- Startup baseline: current contents on both sides are recorded, not pushed.
- Empty payloads and payloads larger than the configurable limit (default 1 MiB) are skipped.
- Single instance enforced with a `flock` lock file.

**Not supported**

- Images, rich text (HTML/RTF), file lists, or any non-text clipboard format.
- Clipboard history.
- If both sides change within the same poll, the macOS change wins and the Ubuntu change is discarded.
- Ubuntu machines without an active GNOME Wayland session.
- Merging concurrent edits.

## How it works

`clipbridge.py` runs as a daemon on macOS and roughly every `0.6` seconds (`CLIPBRIDGE_POLL`):

1. Reads the macOS clipboard with `pbpaste`.
2. Reads the Ubuntu clipboard over SSH by running `wl-paste` there, explicitly setting `XDG_RUNTIME_DIR` and `WAYLAND_DISPLAY` (an SSH session is not part of the Wayland session).
3. Compares a content fingerprint (first 16 hex chars of SHA-256): when one side changed, it writes the new content to the other side with `pbcopy` / `wl-copy`.

Implementation notes:

- SSH connections are multiplexed with ControlMaster (socket stored next to the script) to reduce latency.
- When writing on Ubuntu, `wl-copy` is started with the environment marker `CLIPBRIDGE_OWNER=clipbridge`. After the write, the daemon uses `pgrep -x wl-copy` plus `/proc` (`comm` and `environ`) and terminates only the previous `wl-copy` processes started by this tool; other programs' `wl-copy` processes (including primary-selection ones) are left untouched. Input is passed via a temporary file and `wl-copy` stdout/stderr are redirected to `/dev/null` so old processes do not pile up and the SSH session does not hang.
- A failed write leaves the baseline unchanged so the push is retried on the next poll; error logs are throttled to one line per 30 seconds per category.
- Logs record only payload length and content fingerprint, never clipboard text; `clipbridge.log` is rotated to `clipbridge.log.1` at 1 MB.

## Requirements

| Side | Requirements |
| --- | --- |
| macOS | Python 3 (standard library only; e.g. system python or Homebrew's `python3`); `pbpaste` / `pbcopy` (built in); OpenSSH client; **key-based, passwordless SSH** access to Ubuntu |
| Ubuntu | Active GNOME **Wayland** session; `wl-clipboard` (`wl-paste` / `wl-copy`); OpenSSH server; `bash`, `coreutils` (`base64`, `timeout`, `mktemp`), `procps` (`pgrep`), `grep`, `tr`, and `/proc` (to identify and clean up its own previous `wl-copy`) |

Notes:

- SSH is invoked with `-o BatchMode=yes`, so password prompts are not possible; key auth must already work.
- Install `wl-clipboard` with `sudo apt install wl-clipboard`.
- The default remote Wayland environment is `XDG_RUNTIME_DIR=/run/user/1000` and `WAYLAND_DISPLAY=wayland-0`. If the Ubuntu user's UID or Wayland socket differs, edit `REMOTE_ENV` at the top of `clipbridge.py` (check with `id -u` and `ls /run/user/$(id -u)/wayland-*`).

## Install and configure

1. Clone the repository somewhere without spaces in the path (runtime files and logs live in this directory):

   ```bash
   git clone https://github.com/Mike666wq/clipbridge.git
   cd clipbridge
   ```

2. Install `wl-clipboard` on Ubuntu:

   ```bash
   ssh my-ubuntu 'sudo apt install -y wl-clipboard'
   ```

3. Configure passwordless SSH on macOS, ideally with a host alias in `~/.ssh/config`:

   ```sshconfig
   Host my-ubuntu
       HostName 192.0.2.10
       User ubuntu-user
       IdentityFile ~/.ssh/id_ed25519
   ```

   Verify:

   ```bash
   ssh -o BatchMode=yes my-ubuntu true && echo OK
   ```

4. Configure via environment variables (see [examples/config.env.example](examples/config.env.example)):

   | Variable | Default | Meaning |
   | --- | --- | --- |
   | `CLIPBRIDGE_REMOTE` | `my-ubuntu` (placeholder) | SSH destination (host alias or `user@host`) — set this to your machine |
   | `CLIPBRIDGE_POLL` | `0.6` | Poll interval in seconds |
   | `CLIPBRIDGE_MAX_BYTES` | `1048576` | Maximum payload size in bytes; larger text is skipped |

   The remote `XDG_RUNTIME_DIR` / `WAYLAND_DISPLAY` are set in `REMOTE_ENV` at the top of `clipbridge.py`.

5. Sanity-check both sides manually:

   ```bash
   # macOS
   pbpaste
   # Ubuntu (use your real UID and Wayland socket)
   ssh my-ubuntu 'export XDG_RUNTIME_DIR=/run/user/1000 WAYLAND_DISPLAY=wayland-0; wl-paste --no-newline'
   ```

## Run manually

Foreground on macOS (`Ctrl+C` to stop):

```bash
CLIPBRIDGE_REMOTE=my-ubuntu python3 clipbridge.py
```

Runtime files created in the script directory:

| File | Purpose |
| --- | --- |
| `clipbridge.log` | Run log (rotated to `clipbridge.log.1` at 1 MB) |
| `clipbridge.lock` | Single-instance lock |
| `ssh-control.sock` | SSH ControlMaster multiplexing socket |

All are local runtime artifacts and are ignored by `.gitignore`.

## Autostart with launchd

A generic LaunchAgent template is provided at [examples/com.clipbridge.plist.example](examples/com.clipbridge.plist.example). Copy it and replace `__INSTALL_DIR__`, `__PYTHON__`, `__HOME__`, and `__REMOTE__` with absolute values (plists do not expand `~` or `$HOME`):

```bash
cp docs/examples/com.clipbridge.plist.example ~/Library/LaunchAgents/local.clipbridge.plist
# edit ~/Library/LaunchAgents/local.clipbridge.plist, then:
launchctl bootout gui/$(id -u)/local.clipbridge 2>/dev/null
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.clipbridge.plist
```

- `RunAtLoad` and `KeepAlive` are `true`: starts at login and restarts 5 seconds after an unexpected exit (`ThrottleInterval`).
- stdout/stderr go to `clipbridge.out.log` / `clipbridge.err.log` in the install directory.
- If you change the `Label`, update the `launchctl` commands accordingly.
- Because of `KeepAlive`, launchd will also try to restart the script when it exits due to the single-instance lock; `ThrottleInterval` prevents a busy loop, but keep only one LaunchAgent installed.

## Status and logs

```bash
launchctl print gui/$(id -u)/local.clipbridge | head -30
tail -f <install-dir>/clipbridge.log
```

Typical log lines:

- `clipbridge starting (remote=... poll=...)`
- `baseline mac len=... hash=...` / `baseline ubuntu len=... hash=...`
- `synced mac -> ubuntu len=... hash=...` / `synced ubuntu -> mac len=... hash=...`
- `skip ... (empty or too large)`
- `... change already matches ... hash=...` — both sides already hold the same content
- `ERROR push ... failed` — retried on the next poll (throttled to one line per 30 s)

## Stop and uninstall

```bash
launchctl bootout gui/$(id -u)/local.clipbridge
rm ~/Library/LaunchAgents/local.clipbridge.plist
```

Optional cleanup:

```bash
ssh -O exit -o ControlPath=<install-dir>/ssh-control.sock my-ubuntu 2>/dev/null || true
rm -f <install-dir>/clipbridge.log <install-dir>/clipbridge.log.1 <install-dir>/clipbridge.lock <install-dir>/ssh-control.sock
```

If you created a dedicated SSH key for clipbridge, remove its public key from `~/.ssh/authorized_keys` on Ubuntu and delete the private key locally.

## Privacy and security notes

- **Clipboard contents travel over SSH and stay in the remote clipboard.** Passwords, tokens, one-time codes, and private text copied on either side will appear on the other. Only use this between trusted machines you control, and stop the service when not needed.
- **Logs omit clipboard text but include a content fingerprint (first 16 hex chars of SHA-256) and length.** For low-entropy short text (passwords, PINs) a fingerprint can still be brute-forced offline; protect `clipbridge.log` accordingly.
- **Relies on SSH key auth.** A compromised private key or Ubuntu account can read and write both clipboards; consider a dedicated key protected by a passphrase and loaded into ssh-agent.
- **Remote writes only clean up the tool's own previous `wl-copy` processes**: they are tagged with `CLIPBRIDGE_OWNER=clipbridge`, and after each write the tool identifies and terminates only its own old processes via `/proc/<pid>/environ` and `comm`; other programs' `wl-copy` processes are not killed. The marker is readable by other processes of the same user, and writing still replaces the remote Wayland clipboard content.
- Do not run on shared or public accounts. LaunchAgent plists with embedded environment variables are readable by local users.
- Never commit local configs, logs, lock/socket files, or real clipboard contents (`.gitignore` covers common runtime artifacts).

## Troubleshooting

| Symptom | Likely cause / fix |
| --- | --- |
| Log shows `ERROR push mac -> ubuntu failed`, or Ubuntu reads nothing | Check `ssh -o BatchMode=yes my-ubuntu true` first, then confirm an active GNOME Wayland session exists on Ubuntu (not X11 or a logged-out tty) |
| Ubuntu clipboard reads as empty / `wl-paste` errors | Confirm `wl-clipboard` is installed; verify the UID in `REMOTE_ENV` (`id -u`) and `WAYLAND_DISPLAY` (`ls /run/user/$(id -u)/wayland-*`) |
| `python3 clipbridge.py` exits immediately with no output | Another instance holds `clipbridge.lock`; the daemon is single-instance. Check `launchctl print` or `ps` |
| ~1 second sync delay | Expected: 0.6 s poll interval plus SSH and process overhead |
| Copying an image/rich text does nothing on the other side | Only `text/plain` is supported; non-text clipboards are skipped |
| Large text is not synced | Payloads over `CLIPBRIDGE_MAX_BYTES` (default 1 MiB) are skipped; look for `skip ... (empty or too large)` in the log |
| Nearly simultaneous copies lose the Ubuntu change | By design: macOS wins when both sides change in the same poll |
| SSH ControlMaster socket errors | Remove `<install-dir>/ssh-control.sock` and restart the service (after making sure no stale ssh process is using it) |
| `mac read error` / `ubuntu read error` in the log | Test `pbpaste` and the `ssh ... wl-paste` command manually; error lines are throttled to one per 30 s |
