# clipbridge 使用指南（中文）

`clipbridge` 是一个轻量守护脚本，在 **macOS** 与 **Ubuntu GNOME Wayland** 之间通过 SSH 双向同步**纯文本**剪贴板。

- 不需要在 Ubuntu 上安装常驻服务，也不需要 `sudo`；
- 不使用网络端口、不依赖云服务、不修改系统配置；
- 只依赖系统自带或标准仓库里的工具：macOS 的 `pbpaste`/`pbcopy`，Ubuntu 的 `wl-clipboard`（`wl-paste`/`wl-copy`）。

> 英文概览见 [OVERVIEW.en.md](OVERVIEW.en.md)，仓库根目录的 [README.md](../README.md) 为英文入口。

## 目录

1. [能力范围与限制](#能力范围与限制)
2. [工作原理](#工作原理)
3. [环境要求](#环境要求)
4. [安装与配置](#安装与配置)
5. [手动启动](#手动启动)
6. [开机自启（launchd）](#开机自启launchd)
7. [查看状态与日志](#查看状态与日志)
8. [停止与卸载](#停止与卸载)
9. [隐私与安全注意事项](#隐私与安全注意事项)
10. [故障排查](#故障排查)

## 能力范围与限制

**支持：**

- 纯文本剪贴板（`text/plain`）双向同步：macOS → Ubuntu，Ubuntu → macOS。
- 自动防回环：自己写入对侧的内容不会被再次推回来。
- 启动时以两侧当前内容为基线，不会把旧内容立刻推给对方。
- 空内容、超过大小上限的内容（默认 1 MiB）自动跳过。
- 单实例运行（基于 `flock` 的锁文件）。

**不支持（明确说明）：**

- 图片、富文本（HTML/RTF）、文件列表等非文本剪贴板内容。
- 剪贴板历史记录。
- 同一轮轮询中两侧同时变化时，只保留 macOS 一侧的修改（macOS 优先），Ubuntu 一侧的修改会被丢弃。
- Ubuntu 原生客户端（不经过 Wayland 会话）或没有运行 GNOME Wayland 会话的机器。
- 多个剪贴板并发写入的冲突合并。

## 工作原理

`clipbridge.py` 在 macOS 上常驻运行，每隔约 `0.6` 秒（`CLIPBRIDGE_POLL`）：

1. 本机执行 `pbpaste` 读取 macOS 剪贴板；
2. 通过 SSH 在 Ubuntu 上执行 `wl-paste` 读取剪贴板，并显式设置 `XDG_RUNTIME_DIR` 与 `WAYLAND_DISPLAY`（SSH 会话本身不在 Wayland 会话中）；
3. 用 SHA-256 前 16 位作为内容指纹比较变化：一侧变化就分别用 `pbcopy` / `wl-copy` 写入另一侧。

细节：

- SSH 复用 ControlMaster 连接以降低延迟（socket 文件放在脚本所在目录）。
- 写入 Ubuntu 时会为 `wl-copy` 进程设置环境标记 `CLIPBRIDGE_OWNER=clipbridge`，写入后用 `pgrep -x wl-copy` 结合 `/proc` 中的 `comm` 与环境变量，只清理**本工具此前启动的**旧 `wl-copy` 进程；不会扫描或终止其他程序的 `wl-copy`（包括 primary-selection 的进程）。写入使用临时文件并把 `wl-copy` 标准输出/错误重定向到 `/dev/null`，避免旧进程堆积或 SSH 会话挂起。
- 写入失败时不会更新基线，会在下一轮轮询重试；错误日志每 30 秒最多记录一次。
- 日志只记录内容长度和内容指纹，不记录剪贴板原文；日志超过 1 MB 自动轮转为 `clipbridge.log.1`。

## 环境要求

| 端 | 要求 |
| --- | --- |
| macOS | Python 3（仅用标准库；建议系统自带或 Homebrew 的 `/opt/homebrew/bin/python3`）；`pbpaste`/`pbcopy`（系统自带）；OpenSSH 客户端；已配置到 Ubuntu 的**免密 SSH 密钥登录** |
| Ubuntu | 正在运行的 GNOME **Wayland** 会话；`wl-clipboard` 包（提供 `wl-paste` / `wl-copy`）；OpenSSH 服务端；`bash`、`coreutils`（`base64`、`timeout`、`mktemp`）、`procps`（`pgrep`）、`grep`、`tr` 与 `/proc`（用于识别并清理本工具启动的旧 `wl-copy`） |

说明：

- 守护脚本以 `-o BatchMode=yes` 调用 SSH，**不会**弹出密码输入；没有配置密钥认证会直接失败。
- `wl-clipboard` 安装：`sudo apt install wl-clipboard`。
- 默认远端 Wayland 环境为 `XDG_RUNTIME_DIR=/run/user/1000`、`WAYLAND_DISPLAY=wayland-0`。若 Ubuntu 用户的 UID 或 Wayland socket 名不同，请修改 `clipbridge.py` 顶部的 `REMOTE_ENV`（可用 `id -u` 和 `ls /run/user/$(id -u)/wayland-*` 查看）。

## 安装与配置

1. 克隆仓库到任意目录（路径不要含空格，launchd 模板与日志都放在该目录下）：

   ```bash
   git clone https://github.com/Mike666wq/clipbridge.git
   cd clipbridge
   ```

2. 在 Ubuntu 上安装 `wl-clipboard`：

   ```bash
   ssh my-ubuntu 'sudo apt install -y wl-clipboard'
   ```

3. 在 macOS 上配置 SSH 免密登录，并建议在 `~/.ssh/config` 里定义主机别名：

   ```sshconfig
   Host my-ubuntu
       HostName 192.0.2.10
       User ubuntu-user
       IdentityFile ~/.ssh/id_ed25519
   ```

   验证免密可用：

   ```bash
   ssh -o BatchMode=yes my-ubuntu true && echo OK
   ```

4. 配置参数。所有参数通过环境变量传入，示例见 [examples/config.env.example](examples/config.env.example)：

   | 环境变量 | 默认值 | 说明 |
   | --- | --- | --- |
   | `CLIPBRIDGE_REMOTE` | `my-ubuntu`（占位默认值） | SSH 目标（`~/.ssh/config` 中的 Host 别名或 `user@host`），**请务必改为自己的主机** |
   | `CLIPBRIDGE_POLL` | `0.6` | 轮询间隔（秒） |
   | `CLIPBRIDGE_MAX_BYTES` | `1048576` | 单条文本最大字节数，超出会被跳过 |

   远端 `XDG_RUNTIME_DIR` / `WAYLAND_DISPLAY` 在 `clipbridge.py` 顶部的 `REMOTE_ENV` 中定义。

5. 在 macOS 上验证两侧读剪贴板正常：

   ```bash
   # macOS
   pbpaste
   # Ubuntu（把 UID 和 wayland socket 换成实际值）
   ssh my-ubuntu 'export XDG_RUNTIME_DIR=/run/user/1000 WAYLAND_DISPLAY=wayland-0; wl-paste --no-newline'
   ```

## 手动启动

在 macOS 上前台运行（`Ctrl+C` 退出）：

```bash
CLIPBRIDGE_REMOTE=my-ubuntu python3 clipbridge.py
```

运行时会在脚本目录生成：

| 文件 | 作用 |
| --- | --- |
| `clipbridge.log` | 运行日志（超过 1 MB 轮转为 `clipbridge.log.1`） |
| `clipbridge.lock` | 单实例锁（进程退出后文件保留但锁释放） |
| `ssh-control.sock` | SSH ControlMaster 复用 socket |

这些文件均为本机运行时产物，已在 `.gitignore` 中忽略，请勿提交。

## 开机自启（launchd）

仓库提供通用 LaunchAgent 模板 [examples/com.clipbridge.plist.example](examples/com.clipbridge.plist.example)。复制并通过文本编辑器把 `__INSTALL_DIR__`、`__PYTHON__`、`__HOME__`、`__REMOTE__` 替换为实际绝对路径（plist 中不支持 `~` 或 `$HOME` 展开）：

```bash
cp docs/examples/com.clipbridge.plist.example ~/Library/LaunchAgents/local.clipbridge.plist
# 编辑 ~/Library/LaunchAgents/local.clipbridge.plist 后：
launchctl bootout gui/$(id -u)/local.clipbridge 2>/dev/null
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.clipbridge.plist
```

- 模板中 `RunAtLoad` 与 `KeepAlive` 为 `true`：登录后自动启动，异常退出后 5 秒（`ThrottleInterval`）自动重启。
- 标准输出/错误写入 `clipbridge.out.log` / `clipbridge.err.log`（在安装目录下）。
- 若希望使用其他 Label，请同步修改 `Label` 字段以及后续命令中的 `local.clipbridge`。
- 注意：`KeepAlive` 会在脚本因单实例锁正常退出时也尝试重启（受 `ThrottleInterval` 限制），不会产生重复进程，但请确保只保留一个 LaunchAgent。

## 查看状态与日志

```bash
launchctl print gui/$(id -u)/local.clipbridge | head -30
tail -f <安装目录>/clipbridge.log
```

日志中常见行：

- `clipbridge starting (remote=... poll=...)`：启动成功
- `baseline mac len=... hash=...` / `baseline ubuntu len=... hash=...`：启动基线
- `synced mac -> ubuntu len=... hash=...` / `synced ubuntu -> mac len=... hash=...`：同步成功
- `skip ... (empty or too large)`：空内容或超出大小限制被跳过
- `... change already matches ... hash=...`：两侧内容已一致，无需写入
- `ERROR push ... failed`：写入失败，下一轮重试（30 秒内不重复刷屏）

## 停止与卸载

```bash
# 停止并移除开机自启
launchctl bootout gui/$(id -u)/local.clipbridge
rm ~/Library/LaunchAgents/local.clipbridge.plist
```

可选清理：

```bash
# 停止残留的 SSH ControlMaster 连接（如存在）
ssh -O exit -o ControlPath=<安装目录>/ssh-control.sock my-ubuntu 2>/dev/null || true
# 删除运行时文件（日志、锁、socket）
rm -f <安装目录>/clipbridge.log <安装目录>/clipbridge.log.1 <安装目录>/clipbridge.lock <安装目录>/ssh-control.sock
```

如果为 clipbridge 单独生成过 SSH 密钥，可以从 Ubuntu 的 `~/.ssh/authorized_keys` 中删除对应公钥，并删除本机私钥。

## 隐私与安全注意事项

- **剪贴板内容会经由 SSH 发送到远端并在远端剪贴板中保留**。你在任意一端复制的密码、令牌、验证码、私人文本都会同步到另一端；请只在可信的、受控的机器之间使用，并在不需要时停止服务。
- **日志不记录原文，但记录内容指纹（SHA-256 前 16 位）和长度**。对低熵短文本（如密码、PIN），指纹仍可能被离线字典穷举反推；请像保护剪贴板一样保护 `clipbridge.log`。
- **依赖 SSH 密钥认证**。私钥或 Ubuntu 账号被攻破意味着对方可读取/写入两端剪贴板；建议使用专用密钥并设置口令（通过 ssh-agent 使用）。
- **远端写入只清理本工具自己启动的旧 `wl-copy` 进程**：为其设置环境标记 `CLIPBRIDGE_OWNER=clipbridge`，写入后读取 `/proc/<pid>/environ` 与 `comm` 识别并结束自己此前启动的旧进程，不会 `pkill` 其他程序的 `wl-copy`。但同一用户下的其他进程仍可读取该环境标记，且写入本身会更新远端 Wayland 剪贴板内容。
- 不要在公共或共享账号上运行；LaunchAgent plist 中如写入环境变量，注意该文件对本机用户可读。
- 请勿把本机的 `*_local` 配置、日志、锁/socket 文件、真实剪贴板内容提交到仓库（`.gitignore` 已覆盖常见运行时文件）。

## 故障排查

| 现象 | 可能原因与处理 |
| --- | --- |
| 日志 `ERROR push mac -> ubuntu failed` 或 Ubuntu 读不到内容 | 先执行 `ssh -o BatchMode=yes my-ubuntu true` 确认免密 SSH 可用；再确认 Ubuntu 上有活动的 GNOME Wayland 会话（不是纯 X11 或未登录的 tty） |
| 读取 Ubuntu 剪贴板为空 / `wl-paste` 报错 | 检查 `wl-clipboard` 是否安装；核对 `REMOTE_ENV` 中的 UID（`id -u`）和 `WAYLAND_DISPLAY`（`ls /run/user/$(id -u)/wayland-*`） |
| 手动运行 `python3 clipbridge.py` 立即退出且无输出 | 已有实例持有 `clipbridge.lock`，守护进程是单实例的；用 `launchctl print` 或 `ps` 查看已有进程 |
| 同步延迟约 1 秒 | 正常现象：轮询间隔默认 0.6 秒，加上 SSH 与进程调用耗时 |
| 复制图片/富文本后另一端没有变化 | 仅支持纯文本（`text/plain`），非文本内容会被跳过 |
| 大段文本没有同步 | 超过 `CLIPBRIDGE_MAX_BYTES`（默认 1 MiB）会被跳过，可在日志看到 `skip ... (empty or too large)` |
| 两端几乎同时复制，Ubuntu 侧修改丢失 | 设计如此：同一轮同时变化时以 macOS 为准 |
| SSH ControlMaster 报错或 socket 异常 | 删除 `<安装目录>/ssh-control.sock` 后重启服务（先确认没有残留 ssh 进程占用） |
| 日志出现 `mac read error` 或 `ubuntu read error` | 分别手动运行 `pbpaste` / 上面的 `ssh ... wl-paste` 命令定位；错误日志每 30 秒最多一条 |
