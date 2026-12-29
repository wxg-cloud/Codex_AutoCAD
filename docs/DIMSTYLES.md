# 标注样式（v0.3.0）

沿用现有 Python STDIO MCP → Autodesk ActiveX → AutoCAD 2024 架构；没有安装新依赖或修改 Codex 配置。服务工具由 21 项增加至 27 项。

## 新增工具

|工具|作用|读写性质|
|---|---|---|
|`acad_list_dimstyles`|分页列出名称、句柄、当前样式，同时报告当前文档的 12 项 DIM 设置|真正只读，可用于原图|
|`acad_inspect_dimstyle`|读取指定命名样式在对齐标注上的 12 项设置与有限范围指纹|受控写操作，需要托管图、单位和 request_id|
|`acad_create_dimstyle`|从已有命名样式复制，并可选修改白名单参数|不覆盖同名样式，不切换当前样式|
|`acad_modify_dimstyle`|修改共享命名样式；需要检查指纹与明确确认|修改前保留 `MCP_BACKUP_*` 原生命名样式备份|
|`acad_set_current_dimstyle`|设为后续创建标注使用的当前样式|需确认可能重置当前文档 DIM 覆盖；不重新指定已有标注|
|`acad_apply_dimstyle`|为一个已有模型空间对齐标注重新指定样式|需要实体最新指纹，并确认可能重置该标注的覆盖|

原 `acad_create_dimension` 新增可选 `style_name`。不传此项时沿用旧行为，使用当前命名样式。读取对齐标注时增加 `StyleName`、延伸线点、法向量和 `effective_settings`，实体指纹覆盖这些内容。

## 支持参数

|JSON 参数|官方 ActiveX 属性|范围/含义|
|---|---|---|
|`text_height`|`TextHeight`|正数，文字基准高度|
|`arrowhead_size`|`ArrowheadSize`|非负数，箭头基准大小|
|`scale_factor`|`ScaleFactor`|正数，标注总体显示比例|
|`primary_units_precision`|`PrimaryUnitsPrecision`|整数 0–8；具体显示还受继承的单位格式、零抑制等影响|
|`extension_line_offset`|`ExtensionLineOffset`|非负数，尺寸界线起点偏移|
|`extension_line_extend`|`ExtensionLineExtend`|非负数，尺寸界线超出长度|
|`text_gap`|`TextGap`|非负数，文字间距；本版不开放负值特殊效果|
|`linear_scale_factor`|`LinearScaleFactor`|正数，测量值乘数，**不是总体比例**|
|`dimension_line_color`|`DimensionLineColor`|ACI 1–255、0=ByBlock、256=ByLayer|
|`extension_line_color`|`ExtensionLineColor`|同上|
|`text_color`|`TextColor`|同上|
|`text_style`|`TextStyle`|图内已有、固定高度为 0 的文字样式；不安装字体、不创建文字样式|

长度设置使用目标图纸单位；总体比例会影响最终显示大小。数值上限为 1e9；拒绝布尔数值、NaN、Infinity、未知字段、空修改和显式 null。未改的字段直接省略。

## 使用顺序

1. `acad_status` / `acad_list_drawings` 检查状态、图纸身份及单位。只允许修改服务创建的新图或已备份的工作副本，不能直接写原图。
2. `acad_list_dimstyles` 找到名称。返回的 `supported_document_settings` 是**文档设置，可能含覆盖**，不是任意命名样式的参数。
3. 使用 `acad_inspect_dimstyle` 取得命名样式的 `style.supported_fingerprint`。
4. 需要修改时使用下列结构（替换占位符，单位必须与目标图一致）：

```json
{
  "drawing_id": "替换为当前 drawing_id",
  "generation": 1,
  "request_id": "一个未使用的唯一请求ID",
  "units": "mm",
  "name": "目标样式名称",
  "expected_supported_fingerprint": "替换为 inspect 返回的64位指纹",
  "confirm_shared_update": true,
  "settings": {
    "text_height": 3.5,
    "arrowhead_size": 2.5,
    "scale_factor": 20.0
  }
}
```

5. 单独选择是否设为当前样式，或应用到指定已有对齐标注。切换/应用的确认字段分别为 `confirm_reset_document_overrides`、`confirm_reset_entity_overrides`，必须是 JSON 布尔 `true`（数字 1 不算确认）。
6. 本功能不自动保存。只有用户要求时才调用原有的安全另存工具。

自然语言示例：“在工作副本里，以 Standard 新建‘结构标注’，字高 3.5、箭头 2.5、总体比例 20，设为当前样式，先不要保存。” 不指定图纸单位、实体尺寸时，应先确认而非猜测。

## 安全语义与限制

- 修改命名样式使用官方 `DimStyle.CopyFrom`，不是仅写 `DIMTXT` / `DIMASZ` 文档覆盖。已有引用该样式的标注（包括其他空间/类型）可能受到共享修改影响，因此要求 `confirm_shared_update=true`。实体覆盖或子样式可能遮蔽某些效果。
- 当前实现通过临时 `AddDimAligned` 实体读取命名样式。官方说明 ActiveX 创建标注不自动带入文档 DIM 覆盖。本机 24.3 测试也验证了这一点。创建/检查不切换当前样式、不设置文档 DIM 变量。
- **inspect 不是真正只读**：临时实体会被删除并检查模型空间数量，但仍可能改变 DBMOD、撤销历史，或产生 Defpoints 图层/匿名标注块等数据库记录。不能在用户原图上偷偷执行。
- `supported_fingerprint` 仅覆盖名称、句柄、这 12 项对齐标注设置，不是完整 DIMSTYLE 修订号。没有承诺检测未开放参数、所有子样式或并发人工操作。操作时请暂停人工编辑。
- 仅开放本地图内样式及正总体比例、正测量比例的非注释性样式。零/负比例拒绝；不支持注释性上下文、固定高度文字样式、外部参照依赖样式、样式删除/导入导出、自定义箭头、公差等扩展。
- 已有实体的样式应用仅支持直接模型空间 `AcDbAlignedDimension`；不能当作角度/半径标注批量编辑器。
- AutoCAD 2024 实测重新赋 `StyleName` 会重置实体覆盖。工具明确要求确认并回读 12 项有效值，不承诺保留原覆盖。共享修改不主动为所有引用实体清除覆盖。
- 样式修改先通过 `CopyFrom` 留下原生 `MCP_BACKUP_*` 备份；核对支持参数后才写目标。此备份保留在同一图纸中，不等于另存了一份 DWG。已保存托管图继续沿用原有编辑前文件备份机制。不会自动删除备份样式。
- 临时实体创建/清理或 `CopyFrom` 失败会报告 `PARTIAL_WRITE`、已知句柄和恢复信息。即便检测到过期样式且目标未改，探针产生过写入也保守报告部分写入，并用 `cause=DIMSTYLE_CHANGED` 说明。先检查状态，不得盲目更换请求 ID 重试。
- 丢失响应时，仅能用**相同 request_id 和原参数**查询历史结果；回放结果是历史数据，后续修改前重新读取。`.state/requests.sqlite3` 不可删除。
- 旧 MCP 进程不会热加载新代码。重连服务后检查工具数 27；重连后重新列图绑定，旧代次/实体或样式指纹不得直接复用。原来打开的非托管图仍只读，安全另开工作副本。

## 测试方法

在项目根目录运行：

```powershell
# 26 项新功能离线测试，不连接 CAD
.venv/Scripts/python.exe -B -m unittest discover -s tests -v

# 真正 STDIO MCP 初始化、27 工具发现和输入拒绝；不连接 CAD
.venv/Scripts/python.exe -B scripts/dimstyle_smoke.py

# 实机：只在独立新图中写入，保留新图供检查，不保存/关闭任何图纸
.venv/Scripts/python.exe -B scripts/dimstyle_smoke.py --exercise
```

实机需要与 AutoCAD 同用户、同桌面会话及同权限运行，且只有一个 AutoCAD 2024 进程、没有活动命令/模态对话框。受限沙箱 COM 连接失败不代表 API 不存在，不要因此重装依赖。

2026-12-29 开发机验收：

- 核心离线测试 59 项（原有 33 项 + 本次标注样式 26 项），Python 探针 6 项，总计 65 项通过。
- AutoCAD 2024 的真实 STDIO MCP 验证通过：创建/检查/修改/备份/切换/应用样式、指定样式创建标注、重复请求去重和错误保护。
- 实机写入仅使用独立未保存新图，临时标注已清理；没有保存或覆盖用户图纸。本轮未验收新样式保存 DWG 后重开。
- 测试通过不代表接收者电脑已验收。运行日志只保存在各自本机，不随仓库上传；填充实机验收状态仍见 HATCH 说明。

## 官方 API 核实

以下为 Autodesk **2024 ActiveX** 官方文档，不是 Autodesk 文档 MCP，也不是第三方控制接口。开发时已核实 17 个官方页面，并对 AutoCAD 2024 自带互操作程序集的属性读写签名与 CopyFrom 做过只读反射检查。机器相关研究记录和运行日志不包含在仓库中。

- [DimStyle](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-3227408C-75A9-434C-BD3F-B189A2BE098A.htm) / [DimStyles](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-46478963-D723-44E1-92F2-3E28384E64EA.htm)
- [CopyFrom](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-1C8C71DB-C258-403B-8A41-07CE45AEC087.htm)：接受命名样式、文档或尺寸实体来源；尺寸实体来源带其覆盖，文档来源带文档覆盖。本实现不从文档复制，避免混入当前覆盖。
- [ActiveDimStyle](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-06023FAF-A279-443F-88D5-04735E557D95.htm)：区分命名样式与文档 DIM 变量覆盖，并说明 ActiveX 与交互界面创建标注的区别。
- [StyleName](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-F70A2F76-B986-4742-9863-4A9693C8DA0A.htm)：为已有对象指定图内已定义的样式。
- [TextHeight](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-24195201-FDD5-4C34-A3D4-2DDC21163B90.htm)、[ArrowheadSize](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-6101462A-9A07-4D6D-81E5-9284FA05D413.htm)、[ScaleFactor](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-1192309B-E37B-438D-B6C3-6443D858FC2A.htm)、[PrimaryUnitsPrecision](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-2BA3198C-BC5A-47DC-BBE6-B5A6D94B6425.htm)
- [ExtensionLineOffset](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-C179EEAD-D390-474D-9D1C-7181C0797512.htm)、[ExtensionLineExtend](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-15B9259B-0F39-4FB9-9DB0-8B61116102AC.htm)、[TextGap](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-C9C31690-D036-42A8-871B-7577CBB3427D.htm)、[LinearScaleFactor](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-17D4F009-070C-472A-9B71-9A94FA57788C.htm)
- [DimensionLineColor](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-AEE75290-EE61-4235-8E1C-655D2AABCDF1.htm)、[ExtensionLineColor](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-C93DB94D-B3D0-46A3-8B81-F3B92D4CB345.htm)、[TextColor](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-36320A64-4513-4249-9FF0-ECF19C0B6EC1.htm)、[TextStyle](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-ActiveX-Reference/files/GUID-31E4C32F-89DA-4452-A7A6-2A6A10F15B38.htm)
