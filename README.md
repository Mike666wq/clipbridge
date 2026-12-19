# clipbridge

Bidirectional **plain-text clipboard sync between macOS and Ubuntu GNOME Wayland over SSH**.

`clipbridge` is a small, dependency-free Python daemon that runs on macOS, polls the local clipboard with `pbpaste` / `pbcopy`, and reads/writes the Ubuntu clipboard over SSH with `wl-clipboard` (`wl-paste` / `wl-copy`). No agent, port, cloud service, `sudo`, or system changes are needed on the Ubuntu side.

- [English overview](docs/OVERVIEW.en.md)
- [中文使用指南](docs/USAGE.zh-CN.md)

## Features

- **Bidirectional text sync**: macOS → Ubuntu and Ubuntu → macOS.
- **Loop protection**: content written to the other side is recorded as seen and never bounces back.
- **Safe startup**: current clipboard contents on both sides are taken as the baseline and not pushed.
- **Bounded payloads**: empty content and payloads over the configurable limit (default 1 MiB) are skipped.
- **Minimal footprint**: Python standard library only; logs contain length and a short hash, never clipboard text.

**Not supported:** images or rich text (HTML/RTF/files), clipboard history, merging concurrent edits (macOS wins when both sides change in the same poll), Ubuntu hosts without an active GNOME Wayland session.

## How it works

Every ~0.6 s (`CLIPBRIDGE_POLL`) the daemon:

1. reads the macOS clipboard with `pbpaste`;
2. reads the Ubuntu clipboard over SSH with `wl-paste` (explicitly setting `XDG_RUNTIME_DIR` and `WAYLAND_DISPLAY`, because an SSH session is not part of the Wayland session);
3. when one side's content hash changes, writes it to the other side with `pbcopy` / `wl-copy`.

The SSH connection is multiplexed with `ControlMaster` (socket kept in the script directory). On the Ubuntu side, `wl-copy` is tagged with `CLIPBRIDGE_OWNER=clipbridge`; after each write the daemon terminates only its own previous `wl-copy` processes (located with `pgrep -x wl-copy` and identified via `/proc`), leaving other programs' `wl-copy` processes alone. Failed pushes are retried on the next poll.

## Requirements

| Side | Requirements |
| --- | --- |
| macOS | Python 3 (standard library only), `pbpaste` / `pbcopy` (built in), OpenSSH client |
| Ubuntu | Active GNOME **Wayland** session, `wl-clipboard` (`sudo apt install wl-clipboard`), OpenSSH server, `bash`, `coreutils` (`base64`, `timeout`, `mktemp`), `procps` (`pgrep`), `grep`, `tr`, and `/proc` (to clean up its own previous `wl-copy`) |

SSH **key-based, non-interactive authentication is required**: the daemon invokes SSH with `-o BatchMode=yes` and cannot answer password prompts.

The default remote Wayland environment is `XDG_RUNTIME_DIR=/run/user/1000` and `WAYLAND_DISPLAY=wayland-0`. If your Ubuntu user's UID or Wayland socket differs, edit `REMOTE_ENV` at the top of `clipbridge.py` (find yours with `id -u` and `ls /run/user/$(id -u)/wayland-*`).

## Install

```bash
git clone https://github.com/Mike666wq/clipbridge.git
cd clipbridge
```

1. On Ubuntu install `wl-clipboard`: `sudo apt install wl-clipboard`
2. On macOS configure passwordless SSH (recommended: a host alias in `~/.ssh/config`):

   ```sshconfig
   Host my-ubuntu
       HostName 192.0.2.10
       User ubuntu-user
       IdentityFile ~/.ssh/id_ed25519
   ```

   Verify with `ssh -o BatchMode=yes my-ubuntu true && echo OK`.
3. Set the environment variables (copy [docs/examples/config.env.example](docs/examples/config.env.example)):

   | Variable | Default | Meaning |
   | --- | --- | --- |
   | `CLIPBRIDGE_REMOTE` | `my-ubuntu` (placeholder) | SSH destination: host alias or `user@host` — set this to your host |
   | `CLIPBRIDGE_POLL` | `0.6` | Poll interval in seconds |
   | `CLIPBRIDGE_MAX_BYTES` | `1048576` | Max payload size in bytes |

## Run manually

```bash
CLIPBRIDGE_REMOTE=my-ubuntu python3 clipbridge.py
```

Runtime files created next to the script (all gitignored): `clipbridge.log` (rotated at 1 MB to `clipbridge.log.1`), `clipbridge.lock`, `ssh-control.sock`.

## Autostart (macOS launchd)

Use the generic template [docs/examples/com.clipbridge.plist.example](docs/examples/com.clipbridge.plist.example). Replace `__INSTALL_DIR__`, `__PYTHON__`, `__HOME__`, and `__REMOTE__` with absolute values (plists do not expand `~` or `$HOME`), then:

```bash
cp docs/examples/com.clipbridge.plist.example ~/Library/LaunchAgents/local.clipbridge.plist
# edit the copy, then:
launchctl bootout gui/$(id -u)/local.clipbridge 2>/dev/null
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.clipbridge.plist
```

The template sets `RunAtLoad` and `KeepAlive` (`ThrottleInterval` 5 s). Status and logs:

```bash
launchctl print gui/$(id -u)/local.clipbridge | head -30
tail -f <install-dir>/clipbridge.log
```

## Uninstall

```bash
launchctl bootout gui/$(id -u)/local.clipbridge
rm ~/Library/LaunchAgents/local.clipbridge.plist
# optional: remove runtime files in the install dir and any dedicated SSH key
```

## Privacy and security

- **Clipboard text is sent over SSH and left in the remote clipboard.** Anything copied on either side — passwords, tokens, private text — appears on the other machine. Only use between trusted machines you control, and stop the service when not needed.
- **Logs omit clipboard text but include payload length and a 16-hex-char SHA-256 fingerprint**, which for short low-entropy text (e.g. passwords/PINs) can be brute-forced offline. Protect `clipbridge.log` accordingly.
- **Relies on SSH key auth**: a compromised key or remote account gives read/write access to both clipboards. Consider a dedicated passphrase-protected key loaded in ssh-agent.
- **Remote writes only terminate the tool's own previous `wl-copy` processes** (tagged with `CLIPBRIDGE_OWNER=clipbridge` and identified via `/proc`); other programs' `wl-copy` processes are not killed. The marker is readable by other processes of the same user, and writes still replace the remote Wayland clipboard.
- Never commit local configs, logs, lock/socket files, or real clipboard contents; `.gitignore` covers the common runtime artifacts.

## Troubleshooting

| Symptom | Likely cause / fix |
| --- | --- |
| `ERROR push mac -> ubuntu failed` or nothing read from Ubuntu | Check `ssh -o BatchMode=yes my-ubuntu true`, then confirm an active GNOME Wayland session on Ubuntu |
| Ubuntu clipboard reads empty / `wl-paste` errors | Check `wl-clipboard` is installed; verify UID in `REMOTE_ENV` (`id -u`) and `WAYLAND_DISPLAY` (`ls /run/user/$(id -u)/wayland-*`) |
| Script exits immediately with no output | Another instance holds `clipbridge.lock` (single-instance); check `launchctl print` / `ps` |
| ~1 s sync delay | Expected: poll interval plus SSH/process overhead |
| Images / rich text not synced | Only `text/plain` is supported |
| Large text not synced | Exceeds `CLIPBRIDGE_MAX_BYTES`; see `skip ... (empty or too large)` in the log |
| Ubuntu change lost on simultaneous copies | By design: macOS wins within the same poll |
| ControlMaster socket errors | Remove `<install-dir>/ssh-control.sock` and restart the service |

See [docs/USAGE.zh-CN.md](docs/USAGE.zh-CN.md) and [docs/OVERVIEW.en.md](docs/OVERVIEW.en.md) for the full guides.
