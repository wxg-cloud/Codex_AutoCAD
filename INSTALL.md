# 安装与连接 Codex Desktop

适用于 **v0.3.0 beta**。这是接收者的安装指南，不表示你的电脑已经配置成功。全部命令在正常 Windows 桌面的 PowerShell 中运行，不是在 CAD 命令行中运行。

## 先让 Agent 带你完成

可以直接将仓库地址交给目标 Windows 上的 Agent。请 Agent 先读 [AGENTS.md](AGENTS.md) 与 [AGENT_SETUP.md](AGENT_SETUP.md)；本页提供其应复用的具体步骤，不需要再写一套安装程序。所有安装和配置变更仍须取得必要同意。

已有工程先检查，不要重复创建。标准库体检（不启动 MCP/CAD、不改配置、不联网）：

```powershell
py -3.12 -B .\scripts\doctor.py --json
# 若已有本工程的虚拟环境，优先用它检查依赖：
& .\.venv\Scripts\python.exe -B .\scripts\doctor.py --json
```

体检默认只读解析用户 config.toml 的本服务注册情况，不输出配置正文；`--no-user-config` 可跳过。它不读取项目级配置，不能证明客户端已加载 MCP；没有 CLI 可以手动配置。退出码 0 仅代表没有 FAIL，WARN/SKIP 仍需处理。

## 1. 准备条件

- Windows x64；本项目开发环境为 Windows 11。
- 已合法安装完整版 AutoCAD 2024（内部版本 24.3）；其他版本、LT、Mac 未在本项目验收。
- 已安装 Codex **独立桌面版**并能正常使用，不依赖 VS Code 插件。
- Python **3.12 x64**；分享包不含 Python 或 `.venv`。开发机使用 3.12.14。
- 首次安装依赖需要联网访问你选择的 Python 包源。

先核对随包提供的 SHA-256（只能确认文件一致性，不是作者签名）：

```powershell
Get-FileHash -LiteralPath .\收到的文件.zip -Algorithm SHA256
```

将 ZIP **完整解压**，保留目录结构。以下假定真正包含 `run_server.py` 的目录为 `D:\AutoCAD-MCP`。压缩包有一层顶层目录，可以将该目录重命名/移动到此位置；若使用其他位置，替换本说明及 TOML 中的所有路径。不要直接从 ZIP 运行，也不要把工程放到只读目录。配置后不要随意移动工程。

## 2. 创建自己的 Python 环境

以下命令会在工程内新建 `.venv` 并下载、安装固定的直接依赖，不修改系统 Python，不需要管理员权限。若该位置已有环境，请先确认用途，不要覆盖他人的环境。

```powershell
cd D:\AutoCAD-MCP
py -3.12 -c "import struct; assert struct.calcsize('P') == 8, '需要64位Python'; print('Python位数正确')"
py -3.12 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r .\requirements.txt
```

如果没有 `py` 启动器，使用已安装的 Python 3.12 x64 的完整路径代替 `py -3.12`。不需要激活虚拟环境，也不需要修改 PowerShell 执行策略。不要复制发送者的虚拟环境。

固定的直接依赖为 `mcp==1.30.0`、Windows 下的 `pywin32==312`；传递依赖由 pip 解析，本包不是离线安装包或完整依赖锁定文件。首次安装后可运行 `& .\.venv\Scripts\python.exe -m pip check`。

## 3. 先做不连接 CAD 的检查

```powershell
& .\.venv\Scripts\python.exe -B .\run_server.py --list-tools
& .\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
& .\.venv\Scripts\python.exe -B -m unittest discover -s examples/Python -v
```

应列出 **27** 个工具（包括 `acad_create_hatch`），包内两组测试分别为 **76** 和 **6** 项（tests/ 内含 59 项运行功能 + 17 项只读体检测试，合计 82）。这些检查不启动 CAD、不连接真实图纸；测试在临时目录使用模拟对象，不能代替实机验收。

## 4. 配置 Codex Desktop（两种方式选一种）

官方说明：Codex 支持通过 `config.toml` 配置本地 STDIO MCP，`command`、`args` 和 `env` 指定启动命令、参数及环境变量。Codex CLI 与桌面客户端共享 MCP 配置。参见 [OpenAI Codex MCP 官方文档](https://developers.openai.com/codex/mcp/)。

### A. 手动追加配置（不要求 PATH 中有 Codex CLI）

1. 先检查工程是否存在 `.codex/config.toml` 等配置覆盖，不要盲目修改多份配置。找到 Codex 用户配置，默认是 `~/.codex/config.toml`，其中 `~` 表示接收者自己的用户主目录。若设置了 `CODEX_HOME`，使用其对应的 `config.toml`。
2. **先复制备份已有配置**；不要把整个文件替换成示例。若文件不存在，再建立它。
3. 如果已有 `[mcp_servers.autocad2024]`，先检查原服务用途，不要重复添加 TOML 表或直接覆盖。
4. 将 `codex_mcp.example.toml` 中的两个配置段追加进去，替换为自己的真实绝对路径：

```toml
[mcp_servers.autocad2024]
command = "D:/AutoCAD-MCP/.venv/Scripts/python.exe"
args = ["-B", "D:/AutoCAD-MCP/run_server.py", "--workspace", "D:/AutoCAD-MCP"]

[mcp_servers.autocad2024.env]
PYTHONUTF8 = "1"
PYTHONDONTWRITEBYTECODE = "1"
```

使用 TOML 中的正斜杠形式，路径包含空格时也保留双引号。**不需要在此填写 OpenAI API Key，也不要复制发送者的登录信息或配置文件。** Codex 自身账户/模型配置按你自己的环境处理。

### B. 可选：使用原有注册脚本

仅当 `Get-Command codex` 能找到 Codex CLI 时使用；桌面版用户不应假定该命令已在 PATH 中。

```powershell
# 只预览命令，不写配置
& .\.venv\Scripts\python.exe -B .\scripts\register_codex.py

# 确认预览内容后才执行；会修改自己的用户配置
& .\.venv\Scripts\python.exe -B .\scripts\register_codex.py --apply
```

脚本在修改前备份已有配置到 Codex 主目录的 `backups/`，遇到同名但路径不同的服务会停止。不存在 CLI 时用方式 A；本安装过程不自动为你安装 CLI 或修改 PATH。

## 5. 重新连接并验证

完成配置后重新打开 Codex Desktop 的项目聊天；若仍是旧服务列表，重新启动 Codex Desktop。本地 STDIO 服务由客户端启动，通常不必另开终端手工常驻 `run_server.py`。直接运行后等待输入并不代表卡死。

若 Codex CLI 可用，可在不连接 CAD 的情况下检查客户端是否发现工具：

```powershell
& .\.venv\Scripts\python.exe -B .\scripts\check_codex_connection.py --tools-only
```

该脚本使用本机 Codex 的 app-server 诊断接口，不发起模型生成；对客户端版本有兼容性要求。没有 CLI 或诊断接口不同，不应直接判为 CAD 接口故障，可在桌面客户端检查工具列表。

随后手动启动 **一个 AutoCAD 2024**。CAD 和 Codex 用同一 Windows 用户、同一权限级别运行，避免一方管理员一方普通用户；退出正在执行的命令并关闭模态弹窗。

先在 Codex 中请求：

> 通过 autocad2024 MCP 检查 CAD 状态和已打开图纸列表，只读取，不修改、不保存。

也可从 PowerShell 运行只读 MCP 检查（会在本工程创建新的本地诊断日志/状态目录，不修改 DWG）：

```powershell
& .\.venv\Scripts\python.exe -B .\scripts\mcp_smoke.py
```

确认连接正常后再请求：

> 新建一张毫米图，在 DEMO 层画 100×60 毫米矩形和中心半径 10 毫米的圆。只操作新图，不保存。

需要保存时另行明确要求，输出会在工程 `drawings/output/<唯一编号>/` 下，不覆盖原 DWG。读取已有文件时，将**副本**放在工程内，例如自行创建的 `drawings/input/`；修改必须使用备份工作副本模式。不要把原始客户图纸当作首次测试素材。

## 6. 填充功能：单独的可选实机验收

**真实 CAD 填充在本分享版中尚未验收通过。** 先保存好自己的工作并确认 CAD 空闲，再决定是否运行：

```powershell
& .\.venv\Scripts\python.exe -B .\scripts\hatch_smoke.py --exercise
```

该专项脚本创建一张独立测试图，测试四种原生填充；不修改、保存或关闭用户原图，不保存新测试图，执行后留在 CAD 中供检查。若出现 `PARTIAL_WRITE`、`OUTCOME_UNKNOWN` 或不完整 Hatch 提示，停止写入并人工检查，不换请求 ID 反复尝试。

注意：`mcp_smoke.py --exercise` 与上面不同，**会创建两个测试图并保存新的测试 DWG**；初次检查不要误加这个参数。本次分享包制作没有运行任何实机绘图脚本。

## 7. 常见问题与退出方式

|现象|检查方式|
|---|---|
|找不到 python 或依赖|核对 TOML 的绝对路径、`.venv` 和 pip 安装结果；移动工程后需重新配置。|
|`CAD_NOT_RUNNING`|手动启动完整版 AutoCAD 2024，服务不会自动启动。|
|COM 无法连接或访问被拒绝|同一用户/权限级别，在正常桌面会话中检查；不要默认用管理员或关闭系统安全功能解决。|
|多个实例、错误版本、CAD 忙|仅保留一个目标版本实例，退出命令和弹窗；按工具原始错误进一步判断。|
|只有 20 个工具或找不到填充|确认指向本包，重新连接服务；旧进程不会热更新。|
|`READ_ONLY_BINDING` / `STALE_BINDING`|原图只读或令牌过期，重新查询；编辑用新图/备份工作副本，不绕过保护。|
|部分写入或未知结果|保留本地台账和日志，先检查实际测试图；不要删除 `.state` 或换 ID 重试。|

停止使用时，先备份自己的 Codex 配置，再只删除自己添加的 `autocad2024` 配置段并重新连接客户端；不要影响其他 MCP。删除工程前自行保留其中新生成的图纸。日志、台账和注册配置备份可能含接收者自己的路径、图纸内容或其他敏感配置，不要直接转发，详见 [隐私说明](PRIVACY.md)。

Python 环境参考：[Python 3.12 venv 官方文档](https://docs.python.org/3.12/library/venv.html)。


## v0.3.0 标注样式更新

本次增加 6 个样式工具，总数 27。原有运行功能测试 33 项与标注样式 26 项合计 59 项；另有只读安装体检 17 项，所以 tests/ 共 76 项，再加 Python 探针 6 项，总计 82 项。安装体检不是新增 CAD 功能。接口、限制及实机验收方法见 [DIMSTYLES.md](docs/DIMSTYLES.md)。更新源码后重启本地 MCP 进程；无需新增依赖。scripts/dimstyle_smoke.py 默认只做协议/输入检查，只有显式 --exercise 才会创建独立未保存测试图。不要在用户原图上测试写入。
