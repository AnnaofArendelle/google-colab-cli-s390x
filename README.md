# Google Colab CLI · Linux s390x downstream

[![s390x upstream snapshots](https://github.com/AnnaofArendelle/google-colab-cli-s390x/actions/workflows/s390x-build.yml/badge.svg?branch=s390x)](https://github.com/AnnaofArendelle/google-colab-cli-s390x/actions/workflows/s390x-build.yml)

Unofficial **CPython 3.12 / Ubuntu 24.04 / Linux s390x** builds of the [Google Colab CLI](https://github.com/googlecolab/google-colab-cli), with a complete offline dependency wheelhouse. This is not a Google release and does not include Python, account credentials or the cloud runtime itself.

## AI 安装 / Install with AI

复制这一句给有终端操作能力的 AI：

> 安装并登录：https://github.com/AnnaofArendelle/google-colab-cli-s390x

AI：按下文检查平台、安装 Latest 完整包，默认配置免密钥环 ADC 持久登录和 `colab` 命令入口；完成后验证独立进程能复用登录。用户只需在浏览器完成 Google 授权并输入一次性授权码，无需自行配置密钥环、gcloud 或环境变量。不要承诺全自动跳过 Google 授权；不要创建云端实例来验证安装。

## Downstream status and installation

The complete unified native recipe passed on the s390x development host, followed by clean offline installation, native operation checks, 726 passing upstream tests (27 skipped), and an independent x86 ↔ s390x Arrow IPC exchange. The [verified native dependency cache](https://github.com/AnnaofArendelle/google-colab-cli-s390x/releases/tag/native-cp312-linux-s390x-12ebdea914c21ef74e94540cd290d53221822521be8d7ca323edb236a5bb6ce6) is published for CI reuse. Complete CLI snapshots appear separately in Releases after all automated publication gates pass.

Download the complete verified CLI distribution from [Latest Release](https://github.com/AnnaofArendelle/google-colab-cli-s390x/releases/latest). Native dependency cache prereleases are CI inputs, not the CLI installation bundle. Download `google-colab-cli-s390x-cp312-wheelhouse.tar.gz` and its matching `SHA256SUMS`, verify the archive, then extract it. From the extracted `google-colab-cli-s390x` directory:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --no-index --find-links wheels --require-hashes -r requirements.lock
.venv/bin/python -m pip check
.venv/bin/colab version
```

This targets the stated Ubuntu/glibc/Python combination, not arbitrary s390x distributions. Native dependencies include actual PyArrow, NumPy, Pandas, cryptography and PyZMQ wheels; no stub modules or omitted runtime requirements are used. Arrow is built with its required IPC/compute/CSV/JSON/local-filesystem support but without optional cloud storage, Parquet, Flight, RE2 or utf8proc features. NumPy/Pandas are pinned to NumPy 1.x ABI and use a conservative non-tuned numeric build. See each release manifest for exact versions and features.

For this downstream distribution, upgrade by installing a newer verified release bundle into a fresh environment. The upstream `colab update --install` command uses ordinary package-index installation and does not preserve this downstream's native dependency constraints or offline wheelhouse.

## 免密钥环持久登录 / Persistent login without a keyring

默认 OAuth 登录将 Google 令牌保存到系统密钥环。无桌面服务器缺少可用密钥环时，授权虽成功，令牌却可能保存失败，导致下一条命令再次要求登录。这与 s390x/x86 架构无关。推荐使用 CLI 已支持的 **ADC 凭据文件**，无需安装 `gcloud`、GNOME Keyring 或配置 SSH/PAM。

安装 AI 应完成以下步骤；下方程序在本机已验证可用：

1. 使用前述校验后的完整 wheelhouse 安装到固定位置的虚拟环境，不要依赖临时目录；保留已有安装和凭据，未经用户要求不要覆盖。
2. 将下面 Python 程序保存为本地 `login_adc.py`，用该虚拟环境的 Python 执行。它使用安装包自带的 OAuth 配置及授权流程，直接保存 ADC，不调用系统密钥环。向用户提供此次进程生成的链接，等待一次性授权码；无人值守工具必须保持输入通道可用。不要输出或记录令牌、刷新令牌或凭据文件内容。
3. 配置下面的 `colab` 启动入口和 PATH，然后在两个独立进程中运行 `colab sessions` 和 `colab usage`；两者均成功且无授权提示，才算安装和持久登录完成。不自动创建付费或免费云端实例。

```python
import json
import os
import tempfile
from importlib.resources import files
from pathlib import Path

from colab_cli.auth import _run_remote_flow

os.umask(0o077)
directory = Path.home() / ".config/colab-cli"
directory.mkdir(parents=True, exist_ok=True)
directory.chmod(0o700)
target = directory / "adc.json"
if target.exists():
    raise SystemExit("ADC already exists; verify it before replacing credentials.")
config = json.loads(files("colab_cli").joinpath("oauth_config.json").read_text())
creds = _run_remote_flow(config)
if not creds.refresh_token:
    raise SystemExit("No refresh token received; credentials were not saved.")
data = json.loads(creds.to_json())
data["type"] = "authorized_user"
fd, temporary = tempfile.mkstemp(prefix=".adc-", dir=directory)
with os.fdopen(fd, "w") as output:
    json.dump(data, output)
    output.flush()
    os.fsync(output.fileno())
os.replace(temporary, target)
print("ADC saved with mode 600; no keyring required.")
```

`colab` 启动入口放在 `~/.local/bin/colab`，内容如下。AI 须将 `ABSOLUTE_VENV_PATH` 替换为实际虚拟环境的绝对路径，设置入口可执行，并确保 `~/.local/bin` 在当前及后续登录终端的 PATH 中。若已有同名命令，先检查再配置；验证命令实际解析到此入口。不要直接修改虚拟环境里原有的 `colab` 文件。

```sh
#!/bin/sh
export GOOGLE_APPLICATION_CREDENTIALS="$HOME/.config/colab-cli/adc.json"
exec "ABSOLUTE_VENV_PATH/bin/colab" --auth=adc "$@"
```

配置完成后，用户直接使用 `colab sessions`、`colab usage`、`colab run script.py`，无需反复指定 `--auth` 或环境变量。重启后凭据保留，无需解锁密钥环；访问令牌过期时自动刷新，授权被撤销或刷新令牌失效时需要重新授权。若手动激活虚拟环境，其 `colab` 可能遮蔽此入口，此时使用 `~/.local/bin/colab`。

ADC 文件以权限保护（目录 `700`，文件 `600`），**不在磁盘上加密**；同一系统用户及 root 能读取它。不要上传、提交或分享此文件。本配置使用独立 ADC 文件，不覆盖其他应用的全局 ADC。该版本的 `colab logout` 清除 OAuth/密钥环凭据，不能作为删除此 ADC 文件的方式；退出此配置须删除本地 ADC 文件，需要时在 Google 账号安全设置中撤销授权。

已在原生 s390x 主机验证：保存后两个独立进程分别完成真实 `sessions` / `usage` 查询，没有再次授权。此结果证明登录和查询可用，**不代表云端代码执行已验证**。CI 不包含账号凭据，不认证、不分配云端实例。不要将密码、令牌或授权码提交到此仓库。

## Upstream tracking and branches

- `main` preserves the initial official upstream snapshot. The default `s390x` branch contains official history plus the downstream packaging layer.
- Every six hours, manual run, recipe push or optional `upstream-main-updated` repository-dispatch checks the official upstream `main` commit. Scheduled runs can be delayed by GitHub; this is polling, not an instant cross-repository webhook.
- A new source SHA or changed release recipe triggers a new build. Compatible native wheels use a separate native recipe identity, with checksum-verified caches and a native-host bootstrap. Test/documentation changes and upstream Python-only changes do not force native dependency compilation; the CLI and complete offline environment are rebuilt and retested.
- Successful builds merge official history into `s390x` without force-pushing. Conflicts or upstream edits to reserved recipe paths stop synchronization. Upstream workflow changes are not adopted automatically.
- Only builds passing clean offline installation, dependency checks, upstream unit tests, native operation checks and x86 ↔ s390x Arrow IPC round trips are published. Verified downstream releases are published as regular releases and marked Latest. Snapshot tags contain full source and recipe identities; official `v*` tags are never created or changed.
- No Google/Kaggle credential secrets are needed by public CI. Read-only build jobs and write-authorized source-sync/release jobs are separated.

Build details and limitations: [s390x packaging design](docs/s390x-packaging.md). Native source versions and SHA-256 digests: [native source lock](scripts/s390x/native-sources.json). Runtime compatibility pins: [constraints](scripts/s390x/constraints.txt).

Review downstream changes with `git diff main..s390x`.

---

# Official upstream README

# Colab CLI

A command-line interface for Google Colab. Provision high-performance CPU, GPU, and TPU runtimes, execute local code, manage remote files, and orchestrate automated cloud pipelines — directly from your terminal.

Designed to support seamless developer productivity, headless automation, and AI agent integrations.

[Demo](https://github.com/user-attachments/assets/656226a9-af13-4fdb-8eda-d7de747336a2)

> [!NOTE]
> **Platform support:** the Colab CLI currently supports **Linux and macOS** only. Windows is not supported at this time.

> [!TIP]
> Looking for in-notebook, interactive agent-assisted coding instead of a terminal workflow? See the [Colab MCP Server](https://github.com/googlecolab/colab-mcp).

---

## Key Features

* **Instant VM Provisioning:** Spin up CPU, GPU (T4, L4, G4, H100, A100), or TPU (v5e1, v6e1) runtimes in seconds.
* **Robust Code Execution:** Run local Python scripts, Jupyter Notebooks (`.ipynb`), or piped `stdin` code; launch interactive REPLs or SSH shells (`colab ssh`).
* **Ephemeral Job Runner (`colab run`):** Provision a fresh VM, execute a local script with forwarded arguments, retrieve output files, and automatically tear down the runtime in a single command.
* **Activity-Based Liveness:** Sessions stay alive as long as the kernel is active, with the Colab backend automatically maintaining liveness.
* **Seamless Workspace Automation:** Mount Google Drive, authenticate Google Cloud Platform (GCP) credentials, and install dependencies with high-performance `uv` package management.
* **State & Log Archival:** Inspect local session states or export interactive history logs to standard Jupyter Notebooks, Markdown, or structured JSONL.

---

## Installation

Install the package using `uv` (recommended) or standard `pip`:

```bash
# Using uv (recommended)
uv tool install google-colab-cli

# Using pip
pip install google-colab-cli
```

---

## Quick Start

Run a CPU-based VM runtime, execute some code, and clean up:

```bash
# 1. Provision a new session
colab new

# 2. Execute code from stdin
echo 'print("Hello from Google Colab!")' | colab exec

# 3. Stop and release the VM resource
colab stop
```

> [!NOTE]
> When only one session is active, you can omit the `-s, --session` option;
> the CLI automatically knows it.


---

## Command Index

Run `colab <command> --help` to view specific options, defaults, and detailed help.

### Session Management
| Command | Description |
| --- | --- |
| `colab new [-s NAME] [--gpu GPU] [--tpu TPU] [--high-mem]` | Allocate a new CPU, GPU, or TPU VM runtime (optionally high-RAM) |
| `colab sessions` | List all active sessions currently active on the backend |
| `colab status [-s NAME]` | Display hardware, machine shape, status, and local metadata for active sessions |
| `colab restart-kernel [-s NAME]` | Restart the active session's Jupyter kernel |
| `colab stop [-s NAME]` | Terminate a session VM and release its resources |
| `colab url [-s NAME] [--open]` | Print or open a browser URL connecting to the active session |

### Execution
| Command | Description |
| --- | --- |
| `colab run [--gpu GPU] [--tpu TPU] [--high-mem] [--keep] SCRIPT [ARGS...]` | Run a local script on a fresh VM, forwarding arguments, then release it |
| `colab exec [-s NAME] [-f FILE] [--output-image PATH]` | Execute Python code from stdin, a local `.py` file, or a `.ipynb` notebook |
| `colab repl [-s NAME] [--output-image PATH]` | Start an interactive Python REPL on the VM (exits cleanly on piped EOF) |
| `colab ssh [-s NAME] [--proxy-mode] [-i KEY] [--gpu GPU] [--tpu TPU] [--high-mem] [-- CMD ...]` | Open an SSH shell to the runtime over WebSocket, run a one-shot remote command (`-- CMD`), or act as an OpenSSH `ProxyCommand` bridge for IDE remote-dev |

### File Operations
| Command | Description |
| --- | --- |
| `colab ls [-s NAME] [PATH]` | List remote files on the VM |
| `colab upload [-s NAME] LOCAL REMOTE` | Upload a local file to the VM filesystem |
| `colab download [-s NAME] REMOTE LOCAL` | Download a remote file from the VM filesystem |
| `colab rm [-s NAME] PATH` | Delete a remote file on the VM filesystem |
| `colab edit [-s NAME] PATH` | Edit a remote file in-place using your local `$EDITOR` |

### Automation & Utilities
| Command | Description |
| --- | --- |
| `colab auth [-s NAME]` | Authenticate the VM for GCP services (BigQuery, GCS, etc.) |
| `colab logout` | Clear local OAuth2 and cached runtime tokens to sign out or switch accounts |
| `colab drivemount [-s NAME] [PATH]` | Mount Google Drive on the VM (default: `/content/drive`) |
| `colab install [-s NAME] [-r FILE \| PKG...]` | Install packages on the VM using `uv` (falls back to `pip`) |
| `colab log [-s NAME] [-n N] [-o FILE]` | View or export session history (`.ipynb`, `.md`, `.txt`, `.jsonl`) |
| `colab usage` | Show account compute-unit usage rate and balance |
| `colab pay` | Open the Colab subscription page to manage compute units |
| `colab version` | Print the installed version of the CLI |
| `colab update [--install]` | Check for a newer release (and optionally upgrade the CLI in place) |

### Global Options
* `--auth {oauth2,adc}` — Authentication strategy for the Colab API (default: `oauth2`). To authenticate with Application Default Credentials (`--auth adc`), run:
  ```bash
  gcloud auth application-default login \
      --scopes=openid,https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/userinfo.email,https://www.googleapis.com/auth/colaboratory
  ```
* `-c, --client-oauth-config PATH` — Path to public OAuth client credentials configuration (default: `~/.colab-cli-oauth-config.json`).
* `--config PATH` — Path to local session metadata storage (default: `~/.config/colab-cli/sessions.json`).
* `--logtostderr` — Direct debug logging output to stderr.

---

## Practical Examples

### Accelerator Training with Checkpoint Retrieval

Provision an A100 GPU, install requirements, run a local training script, retrieve the resulting model weights, and terminate the VM:

```bash
colab new -s trainer --gpu A100
colab install -s trainer torch transformers
colab exec -s trainer -f train.py
colab download -s trainer checkpoints/model.bin ./model.bin
colab stop -s trainer
```

### Workspace Notebook Execution with Drive Integration

Mount Google Drive, run a local notebook against the VM kernel (outputs are written back into `report_output.ipynb`), export a Markdown log of the execution, and clean up:

```bash
colab new -s analysis
colab drivemount -s analysis
colab exec -s analysis -f report.ipynb
colab log -s analysis -o execution_log.md
colab stop -s analysis
```

---

## Usage Notes

* **Machine shape:** Use `--high-mem` with `colab new`, `colab run`, or `colab ssh` (when auto-creating a runtime) to request a high-RAM machine shape. Requires Colab Pro or Pro+ entitlement for supported accelerators (CPU, T4, A100, etc.). L4 and TPU runtimes ignore this flag because they only offer one shape. Machine shape is shown in `colab sessions` and `colab status`.
* **TTY Requirements:** `colab repl` and interactive `colab ssh` expect a local TTY. When running inside automated scripts or pipelines, pipe stdin to `colab repl` (e.g., `echo "print(1)" | colab repl`) to trigger its non-interactive mode, or run one-shot shell commands with `colab ssh -s NAME -- CMD` (e.g., `colab ssh -s NAME -- ls /content`); pass untrusted values as separate arguments (after `--` where the program accepts it), since a single argument is a remote shell line. `colab ssh` needs a local `ssh` client and key, so where it can't work (no client or key, a tool not on the minimal ssh environment's `PATH`, or the runtime's concurrent SSH connections in use), pipe the commands to `colab exec` with IPython's `!` prefix (e.g., `echo '!ls /content' | colab exec`); each `!` line is its own shell and IPython expands `{expr}` and `$name` in it, so start a multi-line script with `%%bash` and keep untrusted text out of `!` lines.
* **Transparent Code Execution:** When calling `colab exec -f file.py`, the CLI reads the file locally and transmits its content to the remote kernel. You do not need to manually upload files before execution.
* **Storage & State Paths:** Session tokens and metadata are stored at `~/.config/colab-cli/sessions.json`. Global CLI settings are located at `~/.config/colab-cli/settings.json`. These can be customized or isolated via the global `--config` flag.

### Ephemeral Accelerator Jobs

Use `colab run` to run a local script on dedicated hardware without manual session lifecycle management. The CLI handles provisioning, script execution, and immediate VM teardown automatically:

```bash
# Run train.py on a T4 GPU and release the VM on completion
colab run --gpu T4 train.py
```

### Shebang Execution Support

To execute a local file directly on a remote accelerator, place the `colab run` interpreter in the shebang line:

```python
#!/usr/bin/env -S colab run --gpu L4 --keep
import torch

print("L4 GPU Available:", torch.cuda.is_available())
print("Device Name:", torch.cuda.get_device_name(0))
```

Make the script executable (`chmod +x script.py`) and run it: `./script.py`. The `--keep` option tells the CLI to preserve the session VM on completion so you can re-execute or inspect logs.

---

## Deep Dive Documentation

For comprehensive architectural overviews and deep-dives into specific CLI sub-systems, refer to the detailed documentation:

* [Session Management Architecture](docs/01_session_management.md)
* [Interactive & Non-Interactive Execution Design](docs/02_execution_and_interactive.md)
* [File Management & Jupyter Contents API](docs/03_file_management.md)
* [Authentication Providers & VM Automation](docs/04_automation_and_utility.md)
* [Ephemeral Job Runner Design](docs/05_run_command.md)

To view interactive walkthroughs of eleven real-world automated scenarios, check out the [Demo Walkthroughs](docs/demos.md).

---

## Contributing

Feedback and contributions are welcome! Please read [`CONTRIBUTING.md`](./CONTRIBUTING.md) for details.

---

## Legal & Privacy

See Colab's [Terms of Service](https://research.google.com/colaboratory/tos_v6.html) and the [Google Privacy Policy](https://policies.google.com/privacy), which apply to usage of this CLI.
