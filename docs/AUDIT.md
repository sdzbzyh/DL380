# 第三方审查报告：iPXE 进 BIOS + SoftPaq 刷写全过程

> 审查缘起：用户运行 `cp005041-ipxe-relax.exe` 时 cpqstub 报错
> “A package definition file was not found. The file is not a valid
> Package.” 根因是打包器写了 ZIP 相对偏移而非原厂的文件绝对偏移
> （见 A1）——典型的“意想不到的地方出问题”。本报告以第三方视角
> 对构建→打包→cpqstub→cpqsetup→cqsfbase/驱动→刷写→BIOS 识别→
> iPXE 运行→回退整条链逐环复查，目标是揪出所有隐患，而不是证明
> 方案正确。
>
> 方法与边界：沙箱内做静态取证（反汇编、二进制解析、逐字段对比、
> 镜像模式搜索）与工具加固；**没有目标硬件、没有 Windows 环境**，
> 凡涉及实机行为的结论都标注“未离线证实”，并给出实测确认方法。
> 结论分级：**已确认缺陷**（有实证）、**残余风险**（机理成立但未
> 实测）、**设计已缓解**（现有机制已覆盖并有证据）。

## 当前状态（交接快照，2026-12-11）

接续工作先读这一节。分支 `arena/73ef66f2-dl380`，HEAD 以 `git log`
为准；全部工作已提交并推送（工作区应保持干净，`tools/.cache/` 与
`__pycache__/` 是可再生的忽略缓存，不回仓）。

- **已完成**：iPXE 进原厂 PXE 空槽方案（`docs/PXE.md`）；原厂样式
  SoftPaq 打包与 ZIP 绝对偏移修复（A1）；`--relax-os` 三处补丁；
  全链路审计与残余风险清单（本文件 A1–A17）；`preflight_bios.py`
  母版核对工具；只读 DOS 全片读出器 `tools/BIOSDUMP.COM`
  （`docs/RECOVERY.md` 路径 D，Unicorn 仿真验证，未真机跑过）。
- **用户已实测确认**：run `53095087793` 的新 exe 直接运行已不再报
  “package definition file was not found”（cpqstub 阶段通过）。
  **尚未实机刷写**——用户暂时无法刷机，且 dump 分析通过前不要在
  第二台点 Install。
- **当前待办（用户在第二台目标机执行；目标机只有默认操作系统，
  一律不用 Python，只用 cmd 批处理与 DOS）**：
  1. 管理员 cmd 运行 `tools/collect_info.bat`，带回
     `C:\\DL380INFO`（含 CPQSYSTEM 清单与历史 LOG）；另记 RBSU
     主/备份两银行 ROM 日期、安装器对话框顶部当前 ROM 日期。
  2. 按 `docs/RECOVERY.md` 路径 D 用 `BIOSDUMP.COM` 经 iLO 虚拟
     软驱读出 `BIOSDUMP.BIN`（1 MiB），带回后用
     `tools/preflight_bios.py` 核对布局假设，再决定刷写与母版。
- **约束与禁区**：刷写仍只动空槽 `0x224F8` 与 `0xDCBE9` 两立即数、
  保留原厂 PXE `0x7A000` 与 ROMPaq 回退；分析在本机（可用 Python），
  目标机只跑批处理/DOS 只读程序。
- **关键指纹**：exe 见 `docs/PXE.md` 指纹表（run 53095087793）；
  `BIOSDUMP.COM` sha256 `ef2b6f6b…dd8036`（钉在
  `tools/test_dosreader.py`）；坏构建 artifact 已从 GitHub 删除。

## 结论摘要

| 编号 | 事项 | 等级 | 状态 |
|---|---|---|---|
| A1 | ZIP 相对偏移导致 cpqstub 找不到包（本次事故） | 高 | 已确认缺陷，已修复重建并删坏 artifact；**用户实测直接运行已不再报错**（cpqstub 阶段通过，未实机刷写） |
| A2 | cpqsetup 根本不解析 XML prerequisites | 中 | 残余风险（机理已确认，端到端待实机） |
| A3 | cqsfbase 降级检查与“同版本是否被跳过” | 中 | 残余风险，未离线证实 |
| A4 | Windows 侧驱动链（sysmgmt 预检、老签名驱动） | 中 | 残余风险，未离线证实 |
| A5 | 目标机 BIOS 版本/布局与 P29 母版不一致 | 高 | 已缓解（新增预检工具），须执行 |
| A6 | 链式预检只覆盖 UNDI 路径，不覆盖原生 tg3 与 ROM 模式 | 中 | 残余风险，文档已更正 |
| A7 | ROM 头字段校验深度不足（code type / indicator） | 低 | 已加固 |
| A8 | iPXE builder 镜像未按 digest 固定 | 低 | 残余风险 |
| A9 | 构建走 Actions、artifact 90 天过期、旧坏包混淆 | 低 | 已处理（删坏包）+ 须知 |
| A10 | ROMPaq 容器重编码与原厂解压器兼容性 | 中 | 设计已缓解，循环验证残余 |
| A11 | option ROM 影子空间与双拷贝问题 | 低 | 设计已缓解（证据齐） |
| A12 | exe 改名后 stub 按名派生 XML 名失败、靠 fallback | 低 | 残余风险（fallback 已确认存在） |
| A13 | `--relax-os` 的真实作用面与 64 位限制 | 中 | 机理已确认，需实机闭环 |
| A14 | 未签名 exe/驱动被安全软件拦截 | 低 | 已知，核对哈希后运行 |
| A15 | iPXE ROM 在 POST 的 BEV 行为与双口覆盖 | 中 | 残余风险，与 A6 同源 |
| A16 | iPXE 功能取舍与 HTTPS 缺失 | 低 | 已知取舍 |
| A17 | 回退路径齐备性 | — | 设计已缓解（多重路径） |

## 逐环取证

### A1（已修复）：ZIP 偏移约定——本次事故根因

- 原厂 `cp005041.exe` 的 ZIP 条目偏移是**文件绝对值**：首条目本地头
  偏移 `126976 (0x1F000)`，即壳之后；EOCD 中央目录偏移 `658551`
  亦为绝对值。
- 我们的重打包（`zipfile` 在空缓冲打包后贴壳）写的是 ZIP 相对值：
  首条目偏移 0。Python `zipfile` 读取时自动按 concat 补偿，两头
  都能读，所以本地全部测试通过；但 cpqstub 内置解压器
  （`0x40d390` 起）按存入偏移直查，落进压缩数据，条目列表为空。
- cpqstub 先按自身模块名派生 `<exe名>.xml`（`_wsplitpath` 取名 +
  `.xml`，`0x401d87`），失败后扫描 ZIP 内 `.xml` 条目
  （`0x4031d8`，`_splitpath` 取扩展名比对 `.xml`）；两路都依赖
  解压器先能读出条目表，偏移错则全灭，于是报“package definition
  file was not found”。
- 修复：`tools/pack_softpaq.py` 新增 `_absolutize_zip_offsets`，
  写出时把 EOCD 与每条中央目录偏移加上壳长；`_verify` 强制检查
  绝对偏移约定；新增回归测试。已重建（run 53095087793）并删除
  旧坏 artifact（`18382646847`、`18381948081`）。
- 教训：与原厂二进制格式的“约定”必须逐字段对齐，不能只靠
  现代宽容读取器验收。后续任何格式改动都应与原厂文件做字段级 diff。

### A2：cpqsetup 实际不解析 XML——`--relax-os` 的 XML 改动对本地运行无影响

- 取证：`cpqsetup.exe` 中不存在 `supported_operating_system`、
  `prerequisite`、`major/minor/platform` 等标记字符串（ASCII/UTF-16
  均无），无 `msxml`/`DOMDocument` 字符串，不导入 ole32；其动态
  `LoadLibrary/GetProcAddress` 经核对只用于装载 `cqsfbase.dll` 的
  `GetProperty/Install2/Install3`（字符串在 `0x413c74/0x413c88/
  0x413c94`）。
- 推断：本地双击运行链是 cpqstub 解析 XML（它导入 ole32/OLEAUT32，
  字符串表含 `cpq_package/filename/command/...`）→ 解压 → 按 XML 的
  `<command>` 拉起 `CPQSETUP.EXE`；XML 的 `prerequisites` 主要供
  SSM 远程部署判定，本地安装器不看。
- 影响：`--relax-os` 里给 XML 补 NT 6.0/6.1 行对本地刷机既不帮忙
  也不添乱；真正放行靠三处二进制补丁（见 A13）。XML 改动需保持
  良构以让 cpqstub 的 MSXML 解析通过（已用 XML 解析器验证）。
- 残余：cpqsetup 如何获知标题/参数未经全量反汇编确认；以实机运行
  到安装界面为准。

### A3：降级/同版本检查——可能“干净拒绝”，也可能“静默跳过”

- 取证：`cqsfbase.dll` 存在消息字符串 “Updating to a system ROM
  version prior to %s is not allowed on this system.” 与 “System
  ROM version %s or later is required…”。容器头 `rom_date` 为
  `09/15/2004`，与原厂一致（我们保留原 chunk 头，仅更新 CRC 与
  载荷长度）。
- 推断的两种安全失败：
  1. 目标机 BIOS 比 P29(2004-09-15) 新 → 容器被判“prior”→ 拒绝刷
     写，不会写坏（但也刷不进，须换更新母版重做包）。
  2. 目标机同为 P29 → 日期相等不算 prior，逻辑上应允许；但
     cpqsetup 是否因“组件已安装/版本相同”而跳过实际刷写，未能
     离线证实（相关字符串为资源 ID 间接引用，未做完整数据流跟踪）。
- 缓解：刷后不要只看安装器“成功”提示，必须以可观察行为验收
  （重启后 NIC 启动进 iPXE、或回读 BIOS 比对）。若确认被跳过，
  改走 ROMPaq 介质路径（`docs/RECOVERY.md` 路径 A），该路径按
  介质内镜像直接刷写，不受组件版本逻辑影响。

### A4：Windows 侧驱动链——裸系统可能被前置检查拦下

- 取证：`cqsfbase.dll` 含系统管理驱动版本检查文案（要求
  “System Management Controller Driver 5.25.2195.1 or later”、
  “System Management Driver 4.30.1381.1 or later”），并装载/
  管理 `cpqsysio.sys`、`cpqftbl.sys`。相关检查函数（如
  `0x10004ba0`）在主版本 >4 时走注册表/版本核对路径，具体触发
  条件未能在离线反汇编中完全定性。
- 风险：在未装 HP PSP 的裸 XP 上，安装器可能在驱动检查阶段报
  “驱动不兼容”而中止（这是前置拒绝，不会写坏 Flash）；老签名
  驱动在 XP 上会弹“Windows Logo 测试”警告，须人工选“仍然安装”；
  须以管理员身份运行。
- 缓解：优先在装系统那台机器上先确认能进到刷写进度界面（cqsfbase
  的进度条出现即说明驱动链通）；若卡在驱动检查，可先装 PSP 的
  系统管理驱动，或直接改用 ROMPaq 介质路径（见 A3 缓解）。

### A5：目标机 BIOS 版本与布局假设（本次新增强制预检）

- 事实：包的母版是 cp005041 的 P29 镜像（1 MiB）。空槽、立即数
  位置（`0xDCBE9`）、原厂 PXE 哈希、flash 表都只对这个母版成立。
  DL380 G3 后续还有更新的 BIOS 版本，其布局可能漂移。
- 缓解（已落地）：`tools/preflight_bios.py` 对目标机 dump（裸镜像
  或容器均可）逐项核对：镜像尺寸、flash 表校验、P29 日期字符串
  恰出现 1 次（`09/15/2004`）、`0xDCBE9` 处仍为原厂立即数序列、
  原厂 PXE 区间 sha256 与已知值一致（`4636fa18…a322`）、空槽
  `0x224F8..0x38000` 全 `0xFF`、拷贝源立即数全镜像恰出现 1 次。
  任一失败退出码非 0。刷机前必须对备份 dump 跑通它。
- 读出手段：原厂工具没有只读导出（G3 冗余 ROM 的文件备份不生成，
  iLO 1 只有上传刷写），故新增 `tools/BIOSDUMP.COM` DOS 只读读出器
  （路径 D，见 `docs/RECOVERY.md`）：经 iLO 虚拟软驱在 DOS 下全片
  读出 1 MiB，目标机零 Python、零刷写动作；Unicorn 仿真已验证，
  真机首跑待现场确认。
- 意义：把“母版假设”从文档声明变成可执行门槛；这正是 A1 类
  隐患的防法——假设要能被机器核对，而不是靠人记得。

### A6：链式预检的覆盖缺口（UNDI ≠ 原生 tg3 ≠ ROM 模式）

- `.pxe` 是 PXE NBP 镜像，链式加载时走 **UNDI** 驱动栈（复用
  原厂 PXE 的 UNDI）；`.rom` 进 BIOS 后走 **原生 tg3 驱动**，
  且执行环境完全不同（BIOS 在 ROM 窗口影子拷贝后以 BEV 调用
  ROM 初始化向量，iPXE ROM 还要跑解压桩）。三者代码路径仅部分
  重叠。
- 因此原文档“链式预检证明 iPXE 在 BCM5703X 上能活”表述过强，
  已更正：链式预检只证明 iPXE 本体 + UNDI 路径。
- 缓解路径：用 `.lkrn`（原生驱动镜像）经 iLO 虚拟软盘 + 引导
  器实机启动一次，可覆盖原生 tg3（仍不覆盖 ROM 模式）；ROM
  模式只能在试验机刷机后验收。流程上：链式预检 → 预检工具 →
  试验机刷机 → POST 与双口启动观察，四级逐级收敛风险。

### A7：ROM 头字段校验已补强

- 原有校验已覆盖：`55AA`、声明尺寸、校验和、头部 PCIR 指针与
  扫描命中一致、精确 `14E4:16A7`、Ethernet class、PCIR image
  length == 头部声明尺寸、PCIR 长度区间。
- 本轮新增：PCIR code type 必须为 0（legacy x86）、indicator
  必须带 bit7（末镜像标志），附合成 ROM 变异测试。将来 iPXE
  上游若改头字段，会在打包阶段大声失败而不是刷进机器。

### A8：构建镜像未按 digest 固定

- workflow 使用 `ghcr.io/ipxe/ipxe-builder-x86_64` 浮动标签；
  iPXE 源码 commit 已 pin（`280c195e…`），但 builder 镜像内的
  工具链可能随时间变化。已观察两次构建 ROM sha256 一致
  （`7dee5292…`），短期可复现；长期建议在可用网络环境按 digest
  固定镜像引用（沙箱无法访问 ghcr.io 解析 digest，故本轮仅记录）。

### A9：artifact 生命周期

- 每次 run 上传同名 artifact 并保留 90 天；旧坏构建（相对偏移）
  的 artifact 已删除（见 A1）。后续只认最新 run；90 天后需用
  `workflow_dispatch` 手动重跑。`SHA256SUMS.txt` 在两个 exe 生成
  后统一计算，下载后先核对再用。

### A10：容器重编码与原厂解压器的兼容性论证

- 我们的容器 16 块中仅 chunk 2（空槽所在 64 KiB 块）与 chunk 13
  （立即数所在块）被重编码，其余 14 块的压缩字节与原厂逐字节
  相同；chunk 头沿用原厂原样，仅 CRC 与载荷长度两字段更新。
- 重编码使用 literal-only 的 DCL 编码器（`pkware_dcl.
  compress_stored`），是 DCL 格式最简单的合法子集；原厂解压器
  能解原厂流，理论上必然能解 literal 流。残余风险在于我们的
  编解码器同源自研、互为验证（循环论证），故列为“设计已缓解、
  待试验机首刷确认”而非“已证实”。

### A11：影子空间与镜像唯一性（证据齐备）

- 全镜像搜索：NIC 拷贝立即数模式恰 1 处、BIOS 日期字符串恰 1
  处——1 MiB 镜像内只有一份 BIOS 拷贝，冗余 ROM 是独立芯片
  （由 ROMPaq/bootblock 机制管理），不存在“改了主份漏了备份份”
  的双写问题（刷写工具本身负责双份；本报告范围内无额外动作）。
- ROM 窗口 C0000–EFFFF 共 192 KiB；占用：VGA ROM 32 KiB
  @C0000、Compaq option ROM 8 KiB @EE000、NIC ROM 88 KiB 动态
  分配，三者可共存。拷贝长度即新 ROM 声明尺寸（88,064 B），
  槽尾 776 B 保持 `0xFF`，不会被 BIOS 误扫为第二个 ROM
  （`55AA` 扫描以声明长度为准且校验和覆盖全长）。

### A12：exe 改名与 stub 的双路查找

- stub 第一路按 exe 名派生 XML 名（我们的 `cp005041-ipxe*.exe`
  必然不中），第二路扫描 ZIP 条目取第一个 `.xml` 后缀者
  （`0x4031d8` 已确认存在且逻辑完整）。A1 修复后第二路应可命中
  `cp005041.xml`。
- 残余：stub 还读取 XML 的 `<filename>` 元素文本（`0x4021f0`
  读取 `cpq_package/filename`），未见与模块文件名做强比较；
  若实机仍报同类错误，第一鉴别动作是把 exe 改名为
  `cp005041.exe` 再运行——能跑通则问题在派生名路径，跑不通则
  在 ZIP 条目读取层，两种结果都能快速定位。

### A13：`--relax-os` 补丁的真实作用面

- 反汇编确认三处补丁语义无误：`cpqsetup` 两帮手函数分别要求
  `dwPlatformId==NT(2)` 与（平台 NT 且主版本 ≥5），`cqsfbase`
  一处要求主版本 ≥5；XP Pro 的 `wProductType` 为 1（工作站）
  是原厂被挡的原因，与“是否为服务器 SKU”无关——这正是放宽
  能对症的原因。补丁把短条件跳转改无条件跳转，字节逐一核对，
  对不上整包拒绝。
- 限度：补丁只抬门，不解决驱动问题。包内 `cpqftbl.sys` /
  `cpqpsmi.sys` 是 32 位 NT5 驱动：XP x86 为推荐目标；Vista/7
  x86 版本行已放行但驱动兼容性未实测；64 位系统驱动必然加载
  失败，该路径不要用（改用 ROMPaq 介质或在 x86 系统完成刷写 —
  注意刷写发生在目标机上，介质路径可在任意引导环境完成）。

### A14：未签名与安全软件

- 产物无 Authenticode 签名（替换负载后必然失效），Windows 会
  提示未知发布者；现代杀软可能拦截未签名 exe 或老驱动。XP
  时代环境干扰较小。核对 `SHA256SUMS.txt`/本文档哈希后再运行，
  遇到拦截逐项放行，不要在未核对哈希时关杀软运行来路不明的副本。

### A15：ROM 模式运行与双口（与 A6 同源）

- iPXE ROM 的初始化向量在 POST 阶段由 BIOS 以 BEV 调用：正常
  路径应快速返回并把启动项交给用户选择；若原生 tg3 初始化在
  ROM 模式下异常，最坏表现为 POST 卡在 NIC 初始化。链式预检
  （UNDI）与 `.lkrn`（原生驱动、非 ROM 模式）都覆盖不到这一段，
  只能靠试验机首刷观察。机器为双口板载（两个 BCM5703X 功能），
  两口都须实测；镜像内拷贝点只有一处，BIOS 对每个功能分别以
  同一 ROM 初始化，机理上一致，但未经实机确认。

### A16：功能取舍（已知）

- 精简 profile 去掉 FC/IB/AoE/HTTP-SAN/PNG/PEM/DER/ELF/MultiBoot
  与一批管理命令，HTTPS 默认未启用（需 `#define
  DOWNLOAD_PROTO_HTTPS` 并解决证书信任，且槽内仅剩 776 B，
  必须等量删减置换）。HTTP 明文在受控局域网内启动脚本可接受，
  不要在明文链路上传凭据。逐功能尺寸可通过增减配置实测后置换，
  每次置换都须全量重跑本文档的预检链。

### A17：回退路径（多重，设计成立）

1. 原厂 PXE 字节在 `0x7A000` 从未被改动，镜像级回退只需把两条
   立即数还原并清槽（`optrom.restore_*` 已验证字节级一致）。
2. 包内附 `CPQP2901.92F.stock` 原厂容器，可经 SoftPaq 或 ROMPaq
   介质刷回整机原厂状态。
3. ROMPaq 介质/恢复模式（`docs/RECOVERY.md` 路径 A）不依赖
   Windows 与驱动，bootblock 恢复分支与冗余 ROM 构成硬件级兜底。
- 唯一不能由软件消除的风险仍是刷写瞬间的物理中断：规程要求
  试验机先行、UPS 不断电、刷前用预检工具核对 dump。此项与
  A1 类“逻辑型隐患”性质不同，单列于此以免混淆优先级——本次
  事故表明，真正先咬人的往往是格式约定这类静默假设。

## 建议的首刷执行顺序（汇总结论）

1. 下载最新 run 的 artifact，`sha256sum -c SHA256SUMS.txt` 核对，
   删掉手边旧 exe（坏构建已下架，双保险）。
2. 目标机备份当前 BIOS → `tools/preflight_bios.py <dump>` 全 PASS
   （A5）。
3. 同构建 `.pxe` 链式预检双口通过；有条件补 `.lkrn` 原生驱动测试
   （A6）。
4. 管理员运行放宽版（或标准版）exe，核对哈希；允许老驱动签名
   提示；观察是否进入 cqsfbase 刷写进度（A3/A4）。若卡在驱动
   预检或疑似同版本跳过，不要反复点原厂 exe——改 ROMPaq 介质
   路径并把现象记下。
5. 刷后验收：POST 无异常卡顿、两口均能进 iPXE、脚本可达；任一
   不满足用 stock 容器按第 4 步的同路径刷回（A17）。
6. 验收通过后再把流程固化到日常机器；在此之前所有结论按
   “未实机证实”对待。

## 本轮随报告落地的变更

- `tools/preflight_bios.py` + 测试：目标机 dump 与 P29 母版假设
  的可执行核对（A5）。
- `tools/package_ipxe_bios.py`：PCIR code-type / indicator 校验
  （A7）+ 变异测试。
- `docs/PXE.md`：链式预检表述更正（A6）、安全门槛加入预检步骤、
  指向本报告。
- 删除两件坏构建 artifact，仅保留 run 53095087793 的好构建。
