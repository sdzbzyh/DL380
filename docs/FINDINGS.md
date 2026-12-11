# 逆向分析结果（已验证）

本文记录对仓库中两个 SoftPaq 的实际分析结论。每条都有对应文件名/偏移/校验值，
可用 `tools/` 下的脚本复现。

---

## 1. 两个包分别是什么

| 组件 | SoftPaq | 内容 | 发布日期 | 适用机型 |
|---|---|---|---|---|
| BIOS (System ROM) | **CP005041** | P29, `CPQP2901.92F` | 2004-09-15（包 2004-10-21） | ProLiant DL380 G3 |
| iLO 固件 | **CP023366** | iLO **1.96**, `ilo196.bin` | 2014-04-30（build 2014-04-16） | DL380 G3/G4、DL360 G2–G4、DL580、BL 系列等 |

- BIOS 包的 `readme.txt` 明确说明只支持 Windows NT 4.0 / 2000 / Server 2003，
  需要跑 `cpqsetup.exe`（在线刷写），或 `cpqsetup.exe /s /r`（静默 + 重启）。
- iLO 包的 `README.TXT` 说明这是“Options ROMPaq Firmware Upgrade Diskette”，
  即**软盘镜像方式**的本地刷写，最高支持到 Windows Server 2008 x64 / RHEL 5。
- 两个包里的 `.sys` 都是给 NT 系内核用的（`cpqpsmi.sys` 2002、`cpqftbl.sys` 2004、
  `cpqsysio.sys` / `CpqCiDrv.sys` 2007–2009），在 Windows 10/11 x64 上会因
  驱动签名/内核变更而无法使用。

## 2. BIOS 镜像：已完整解出，可无损重建

这是本次分析最有价值的结果。

### 2.1 容器格式

`CPQP2901.92F` 不是裸 ROM，而是 16 个记录串联：

```
每条记录 = 0x48 字节头 + PKWARE DCL 压缩的 64 KB 块
  +0x00 u32 镜像总大小 = 0x00100000（16 条记录里都是同一个值）
  +0x04 u32 CRC-32(压缩载荷)
  +0x08 魔法 2f 19 01 01
  +0x0C "CPQP290"   +0x14 "09/15/2004"
  +0x3C 三个字节 02 10 00（类型标记）
  +0x3F u32 压缩长度（记录之间没有对齐，紧接上一条记录末尾）
  +0x48 ...压缩数据...
```

16 × 64 KB = **1 MiB**，正好是一颗 Intel 82802AC FWH（8 Mbit）的容量；
DL380 G3 是 32 位平台（ServerWorks GC-LE + Xeon DP），有冗余 ROM 双 Bank。

因为记录头里没有每块的地址字段，块顺序即镜像顺序：第 N 块占
`[N*64K, (N+1)*64K)`。在 32 位 x86 上，镜像偏移 X 对应物理地址
`0xFFF00000 + X`（DIMM 末端的 A0000–FFFFF 窗口），所以第 15 块恰好是
`0xFFFF0000–0xFFFFFFFF`，其中 `0xFFFF0` 是复位向量。

### 2.2 压缩算法

载荷是 **PKWARE Data Compression Library (“implode”)**，不是加密：

- 证据：`cp005041/cqsfbase.dll` 中包含
  `PKWARE Data Compression Library for Win32` 与
  `PKWARE Data Compression Library Reg. U.S. Pat. & Tm. Off.`
- 用 Mark Adler 的 `blast.c`（zlib contrib，公有领域）验证：16/16 条记录解压成功，
  每条正好 64 KB。
- 校验：16 条记录头里的 CRC-32 全部匹配压缩载荷。
- `tools/pkware_dcl.py` 是 blast 的纯 Python 移植，输出与 C 版**逐字节一致**。

### 2.3 解出来的镜像里有什么

`tools/cpqrom.py cp005041/CPQP2901.92F out.bin` 得到 1 MiB 镜像，SHA-256
`88189508809a57c9fbc50afe13c7646f55fd6ea7298cbe0510df2737cec73314`。内容：

- `0x00000`：`KGD,GRK,RHM,...` 密钥表（与 `0xDE000` 处的一串一致）
- `0x10000`：FAT12 文件系统（“Virtual Install Disk”，MSDOS5.0 引导扇区），
  内含 SmartStart 相关文件：`STARTIE.BAT`、`TOP.EXE`、`DSS.INF`、`TXTSETUP.OEM`、
  `VFLOPPY.TXT`、HTML 欢迎页
- `0x20000`：Windows 驱动（`startdss` — HP Dynamic Setup Support Driver，
  PDB 路径 `E:\Projects\Gambit\src\driver\startdss\...`）
- `0x38000`/`0x3C12E`/`0x4059F`（以及 0x3E6xx 处的 `0x1EC37` SMBIOS 结构）：Compaq 诊断工具 v2.02a（内存/CPU/启动盘自检，
  多语言：英/法/意/德/西）
- `0xA0000`：BIOS 代码/数据区（压缩后的 16→F 映射详见第 3 节）
- `0xB0000`–`0xBE000`：`ALL`/`Menu>` 交互文本、`FACP`/`APIC` ACPI 表、POST 错误消息
- `0xB9000`–`0xBE000`：全部 POST 错误消息（1611 风扇、207 内存、
  114/115x COM 口冲突、1612 电源、1609 电池等）
- `0xE0000`：FAT12 引导扇区 `eb 08 COMPAQ`，`0xDE000` 页脚
  `...Copyright COMPAQ Computer Corporation 1982,04***`
- `0xDFFCA` 附近：`09/15/2004PCI01NVRM`（BIOS 日期戳）
- `0xD4F70`：`RSD PTR `（ACPI 根指针），`0xBB3BB` FACP 表
- 多处 `_SM_`（SMBIOS 入口）：`0x1EC37 0x3A783 0x3E7D7 0x7C3E2 0x893D6 0xD4F90`
- `0xFFFF0`：8086 复位向量 `EA 00 50 00 F0`（远跳 0xF000:0x5000）
- 关键词：`Intel(R) Xeon(TM)`、`533 MHz/400 MHz FSB` 混插告警、
  `System will ONLY boot ROMPAQ Utility`（灾难恢复模式）

### 2.4 能不能改

**可以，而且不需要破解任何签名。** 已验证：

- `cpqrom.pack(chunks)` 对未修改的输入**逐字节还原**原始 `.92F`。
- 修改任意 64 KB 块后重新打包，再解包，镜像符合预期、CRC 全部正确。
  修改过的块用 `tools/pkware_dcl.py` 里的 literal-only 编码器重新压缩
  （体积会增大约 12%，对 1 MiB ROM 无所谓）。
- 该编码器产出的流已被 C 版 blast 验证可解码。

上机前还要解决的两件事（ROM 内自校验和、备份 Bank 的切换）见
`MODERNIZATION.md` 第 1.3 节。

### 2.5 `CPQSFP29.CFG`

169 字节，整体 XOR `0x81` 混淆。解出后是 12 字节一条的模块表：

```
product             = HP ProLiant DL380 G3
version             = P29
rom_name            = CPQP29??.???
cpqftbl             = CpqFTbl
cpqpsmi             = CpqPSmi
config_base         = 0xffe00000
config_limit        = 0x00010000
flash_block_size    = 0x00000010
flash_block_count   = 0x0000000f
rom_config_name     = CPQROMCONFIG
```

即 16 个 64 KB Flash 块 + 1 个 `0xffe00000` 起始的配置/NVRAM 块。

## 3. iLO 镜像：结构清楚，但**不要改**

`ilo196.bin`（2 MiB，SHA-256 `73fd0092...`）的情况完全不同：

- 布局：`0x000000` 为明文引导块（明文块内还有 ThreadX RTOS 痕迹与
  “Image validated / Unsupported flash / Programming part / rebooting”
  一类字符串，属 iLO 自身固件的自描述），`0x010000`、`0x030000` 为
  带 24 字节头的签名镜像，`0x130000` 为 2002 年的旧块，`0x16A498` 之后全 `0xFF`。
- 高熵（7.99–8.00）+ 引导块里 “Image validated” / “no go” 说明镜像有
  **签名校验和失败回滚**；iLO 1 又没有 iLO 3/4 那种安全覆盖开关，
  刷坏基本等于换一片 BGA Flash。
- 结论：iLO 侧只做“怎么刷”的现代化（自动化脚本），**不做二进制修改**。

## 4. 有意思的对照

BIOS 和 iLO 用的是两条完全不同的技术路线：BIOS 是 Compaq 时代的
PKWARE 压缩容器（2004 年，无签名），iLO 是 2014 年的签名镜像。
iLO 1.96 事实上是 HP 为这批机器发布的**最后一个**固件（2014-04-30，
之后只有修复 Heartbleed 扫描导致 iLO 卡死的补丁），而 BIOS 停在 2004 年。
