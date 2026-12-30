# AutoCAD 2024 + Codex MCP

**v0.3.0 beta · Windows 本机部署 · Codex Desktop**

## 把仓库地址发给 Agent，让它带你安装

直接将下面的仓库地址复制给你在目标 Windows 电脑上使用的 Agent：

```text
https://github.com/wxg-cloud/autocad-2024-codex-mcp
```

**收到地址的 Agent：请先阅读 [AGENTS.md](AGENTS.md) 和 [AGENT_SETUP.md](AGENT_SETUP.md)，按任务书检查环境、申请必要授权、复用现有安装、完成配置与分层验收。不要重新开发，也不要直接运行实机绘图脚本。**

Agent 会先检查 Windows、AutoCAD 2024、Python 与 Codex；安装依赖、修改配置前仍会询问。只有网页/云端权限的 Agent 无法直接控制你的本机 CAD，需要交接给目标 Windows 上能执行本地任务的 Agent。只发地址不等于后台自动安装成功。

- 给 Agent 的入口：[安装接入任务书](AGENT_SETUP.md)。
- 自己安装或排错：[完整安装说明](INSTALL.md)。
- 只读环境体检：`py -3.12 -B scripts/doctor.py --json`；已有工程环境时使用 `.venv/Scripts/python.exe`。体检不安装、不启动 MCP/CAD、不写配置；WARN/SKIP 需要继续检查。

这不是已安装的软件，也不是在线 MCP 地址。接收者需要在自己的电脑建立 Python 环境并配置 Codex Desktop。请先阅读 **[安装说明](INSTALL.md)**。本包不会自动安装软件、修改配置或启动 CAD。

沿用项目架构：**Codex Desktop → Python STDIO MCP → Autodesk ActiveX/COM → AutoCAD 2024**。这是自研的 AutoCAD 控制 MCP，不是 Autodesk 官方文档 MCP，也不代表 Autodesk 官方产品。

## 功能与验收状态

- 共 **27 个工具**：图纸状态、新建、备份工作副本、图层、几何绘制、单行文字、对齐尺寸、读取、简单编辑、另存 DWG。
- 新增 `acad_create_hatch`：原生 `AcDbHatch`，不是密集线模拟；支持 SOLID、ANSI31、ANSI32、AR-CONC。限制与错误处理见 [HATCH 说明](docs/HATCH.md)。
- 基础 20 个工具已在开发机完成真实 AutoCAD 和 MCP 验证；这不等于接收者电脑已通过验收。
- 填充已通过代码、离线测试及 Codex 工具发现检查；**真实 AutoCAD 填充验收仍待完成**。此前尝试在 CAD 未启动时停止，未执行实际填充。请将该版本作为测试版，先在独立测试图上验证。
- 新增 6 个标注样式工具：列出、检查、创建、修改、设为当前、应用到已有对齐标注；支持 12 项白名单参数，详见 [标注样式说明](docs/DIMSTYLES.md)。原有创建标注工具增加可选 style_name。标注样式已通过独立新图的真实 MCP + AutoCAD 2024 验收。
- 包内 tests/ 离线测试 76 项（运行功能 59 + 安装体检 17）、Python 探针测试 6 项，共 82 项，不需要 CAD。离线通过不等于所有实机操作通过。
- 更新部署后需要重启本地 MCP 进程；预期发现 27 个工具。重启后重新读取图纸绑定及指纹，不复用旧会话令牌。

## 安全边界

1. 只连接已经启动的 AutoCAD 2024，不自动启动 CAD。建议仅运行一个 `acad.exe`，CAD 与 Codex 使用同一用户和权限级别。
2. 用户原本打开的图纸只读；写操作限服务新建图或备份工作副本。绘图前明确单位和尺寸。
3. 仅在用户明确要求时保存；另存到 `drawings/output/<唯一编号>/`，不覆盖源 DWG。
4. 写请求使用唯一 `request_id`，编辑需最新实体指纹；响应丢失时不能换新 ID 盲目重试。部分写入、结果未知时停止并检查实际图纸。
5. 服务重启后旧图纸令牌失效，原有打开图不会自动变成可写。
6. 当前写入主要限模型空间、WCS XY、z=0；暂不支持复杂块/外参、多重引线及 C# 事务桥接。MCP 不提供任意命令、LISP 或代码执行接口。

## 包内文件

```text
README.md                 本说明与发给 Agent 的入口
AGENTS.md                 公共 Agent 工作边界（不含开发机私有记忆）
AGENT_SETUP.md            检查、授权、安装与分层验收任务书
INSTALL.md                接收者安装、配置、验证与排错
PRIVACY.md                分享范围、排除项与日志注意事项
codex_mcp.example.toml     需替换绝对路径的配置示例
MANIFEST.json             每个载荷文件的 SHA-256 与大小
requirements.txt
run_server.py
src/autocad_mcp/           现有服务源码
scripts/                  只读体检、注册、连接检查、实机验收脚本
tests/                    核心离线测试
examples/Python/          原有 COM 探针及离线测试
docs/HATCH.md             填充支持范围与官方 API 依据
docs/DIMSTYLES.md         标注样式工具、参数、安全语义与测试方法
```

这是精简运行源码包，不是完整开发档案。图纸、虚拟环境、请求台账、日志、备份、个人配置及含本机记录的研究文档不在包内；依赖从接收者选择的 Python 包源安装。

## 授权与第三方软件

项目尚未选择开源许可证。交付本 ZIP 不等于授予通用开源许可；如需公开发布、转售或再分发，请先与项目所有者确认授权范围。未附带 Autodesk 安装程序、DLL、PAT、模板或 Python 第三方包。AutoCAD、Codex、Python 及各依赖的使用遵循其各自条款。
