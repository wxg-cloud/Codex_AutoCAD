# 原生 HATCH 填充（测试版）

工具：`acad_create_hatch`，版本 v0.2.0。创建真实 AutoCAD `AcDbHatch`；代码、离线测试及工具发现已通过，**真实 AutoCAD 填充验收仍待完成**。本说明不是实机通过报告。

## 支持范围

- 图案：`SOLID`、`ANSI31`、`ANSI32`、`AR-CONC`。
- 单个已存在的闭合圆，或无自交、无 bulge 的简单直边闭合轻量多段线；矩形工具生成的边界可用。
- 模型空间、WCS XY、z=0；仅服务新建图或备份工作副本。
- 图层、ACI 颜色、图案比例、附加旋转弧度、关联边界。省略颜色时使用 ByLayer。
- 先读取边界，提交真实句柄和最新指纹；不改变边界、不自动保存。

不支持拾取点自动找边界、多实体拼接、孔洞/岛、渐变、自定义 PAT 和曲线多段线。原有移动/复制/修改/删除工具仍限原来的简单实体，不接受 Hatch；可在 CAD 中手工编辑。

SOLID 要求 `scale=1`、`angle_rad=0`。其他图案的比例范围为 0.0001～1,000,000，并有保守密度保护：边界包围框对角线 / scale ≤ 1000；超出时创建前拒绝并返回建议比例。实际间距依赖图纸 MEASUREMENT 与 Autodesk PAT 定义。`angle_rad` 是附加旋转；ANSI31 默认方向本来为 45°。

## 自然语言测试

先确认 CAD 状态和单位，再在独立测试图中请求：

> 新建毫米图，画 100×60 毫米矩形，使用原生 ANSI31 填充，比例 10、附加旋转 0、保持关联，不保存。

> 在另一张新图画半径 10 毫米的圆，并用红色 SOLID 原生实心填充，不使用同心圆模拟，不保存。

专项脚本和副作用见 [安装说明](../INSTALL.md)；不要直接在生产原图首次测试。

## 原生接口顺序与失败

先准备边界的 IDispatch SAFEARRAY，再执行 `AddHatch → AppendOuterLoop`；附外环前连新 Hatch 的句柄、图层都不读取或写入。之后设置属性、求值、刷新，读回原生类型、图案、面积、环数、颜色并核对边界未变。

外环失败可能留下不完整原生对象。若返回 `PARTIAL_WRITE`、`OUTCOME_UNKNOWN` 或 `hatch_may_be_incomplete=true`，停止后续写入并人工检查 CAD；不自动查询/删除未完成对象，不换新请求 ID 盲目重试。同一 ID 与参数只回放原历史结果，不代表重新确认当前图纸状态。

## Autodesk 2024 官方 API 依据

- [AddHatch](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-BAF2BEDD-489A-42D1-92B1-698DC9DAE675.htm)
- [Hatch 对象及创建限制](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-92A2B30F-1B74-4894-850A-5505F3B5944B.htm)
- [AppendOuterLoop](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-4CA06494-CDFF-46FA-9E1D-A0E8220F69F4.htm)
- [Evaluate](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-04E0FB2D-919A-46A0-A715-541A4AA8CB1A.htm)

本包不附带 Autodesk DLL 或图案定义；运行时使用接收者自己安装的 AutoCAD 2024。
