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

## 5. 中文化逆向补充（本轮新增，全部已验证）

### 5.1 屏幕文字的输出路径

| 事实 | 证据 |
|---|---|
| POST/菜单走 **INT 10h AH=0Eh** 电传输出 | 13 处 `b4 0e cd 10`：0x38302、0x385E5、0x385EE、0x38606、0xB0967… |
| 系统 BIOS 不自带字库 | 全镜像搜 `'A'` 字形（`00…00 38 6c c6 c6 c6 fe…`）只命中 **0x8CB02** |
| 字形属于 VGA Option ROM | ATI Rage XL ROM @ 0x8A000（64×512B = 32 KB），字形表 **0x8C6F2** |
| 字形表规格 | 256 字形 × 16 B，每 B 一行，MSB 最左（标准 VGA 8×16） |
| 0x9E002 / 0xD2B89 / 0x19669 等"字形样"数据 | 均无法构成 256 连续字形，**不是**字体 |

### 5.2 语言表（4 张）与消息块

```
0x9E300 + k*0x400   k = 0..3         每张 7 条 8 字节记录
  +0  u16 段 = 0x00E3
  +2  u16 偏移        实际地址 = 0x30000 + 偏移
  +4  u32 槽号 = k
```

7 条记录 = 7 个语言列：

| 记录 | 块 | 内容 |
|---|---|---|
| 0 | 0x3C000 | 诊断代码块 |
| 1 | 0x3C200 | POST 错误文本（英文） |
| 2 | 0x3C400 | 法语 |
| 3 | 0x3C600 | 意大利语 |
| 4 | 0x3C800 | 德语 |
| 5 | 0x3CA00 | 西班牙语 |
| 6 | 0x3CC00 | 西班牙语（续） |

英文屏显串集中在 **0x3C3A0–0x3C561**（0x3C561 之后是 CPU 模块记录，不是文本），
句柄 0 的横幅在 **0x38000**（到 0x380B6）。

**本地化区不是整齐的页**：每个语言块内部依次是
`[英文串副本] [该语言翻译] [结构数据]`，结构数据夹在串之间
（0x3C561 CPU 模块记录、0x3C75F 跳转表、0x3CBD5 代码碎片）。
因此整块清零会破坏固件；逐串替换会让后序串错位，因为
0x9F000 起的索引表按 **0x20 步进**寻址整个 0x3C000–0x3FFE0 区。
唯一安全的做法是只改语言表记录（20 字节）。

### 5.3 码页使用情况

* 英文可读字符串中 **0x80–0xFF 出现次数 = 0**；
* 这些码位原本被 FR/IT/DE/ES 的重音字母占用（`0x82=é`、`0xA2=ó`）；
* 删除四种语言后整段成为死数据 → 可回收给汉字（128 码位 = 64 个汉字）。

### 5.4 可用的空闲区

| 区域 | 大小 | 用途 |
|---|---|---|
| 0x21A00–0x37FFF | ~91 KB | VFD 之后的空闲（勿动，属 FAT12 卷） |
| 0x224F8 起 | 86.8 KB | 全 0xFF 空洞，可放第二套字库 |
| 0x3C400–0x3CE00 | 2.5 KB | 删除语言后释放 |

### 5.5 VGA ROM 校验

ATI ROM 为**标准字节和**校验（`sum(0x8A000..0x92000) & 0xFF == 0`，
校验字节在 0x8A005）。任何字形改动后必须重算，否则 ROM 不会被 VGA BIOS 接受。

## 6. 刷写机制（本轮新增，全部已验证）

这一节回答"能不能不用官方 `cpqsetup.exe` 刷写"。答案是**能**，
因为官方那层壳只是把镜像交给 BIOS 自己的 flash 描述符表。

### 6.1 `cpqsetup.exe` 不是刷写器

- `cpqsetup.exe` 里**没有**任何 `ROMPAQ` / `FLASH` / `.BIN` 字符串，
  它只做硬件检测 + 安装 + 调驱动。
- 真正的硬件访问在 `cpqftbl.sys`（"ProLiant Flash Table Driver"，
  PDB 路径 `src\romflash\windows\cpqftbl\`）：`MmMapIoSpace`、
  `READ_PORT_*`/`WRITE_PORT_*`、`HalGetBusDataByOffset`。
- `cpqpsmi.sys`（"Compaq System Firmware Driver"）是 SMI 通道，另一条路。

### 6.2 驱动怎么找到表

`cpqftbl.sys` 文件偏移 `0x894`：

```asm
6a 09            push 9              ; 8 字节签名 + NUL
68 5c 08 01 00   push 0x1085c        ; "$CPQFLSH"（.data VA）
57               push edi            ; 映射窗口
57               push [ebp+8]        ; 设备扩展
e8 ...           call <扫描>
```

扫描范围：物理 `0x10000` 长度 `0xF0000`，即传统 1 MB 窗口。

### 6.3 两处表与它们指向的描述符

| 镜像偏移 | 签名 | count | 日期 | 指针 | → 镜像 |
|---|---|---|---|---|---|
| `0xDE10F` | `CPQFLSH\0` | 6 | `08/11/1977` | `0xFFFFE000` | `0xFE000` |
| `0xF4F51` | `$CPQFLSH\0` | 2 | `08/11/1977` | `0xFFFFE44C` | `0xFE44C` |

注意 `0xF4F51` 处的表带一个 `$` 前缀（`0x24`），而 `0xDE10F` 处没有。
`0xF4F50` 是 `0xFF`，属于前一条 `jmp` 的末字节；`0xF4F51` 才是 `$`。
两种形式都要接受，`optrom`/`flashtbl` 都做了兼容。

表头结构（两者相同）：

```
+0   char[8]  "CPQFLSH\0"
+8   u32      entry count
+12  u32      reserved = 0
+16  char[10] 日期，无终止符 "08/11/1977"
+26  u32      物理指针（FWH 映射基址 0xFFF00000）
```

`0xFFFFE000` 是 4 GB 空间最后 8 KB，即 FWH 顶部的 NVRAM 页。

### 6.4 描述符块与控制器记录

`0xFE000` 头 0x12 字节：`u16 0x0031 | u16 0x0014 | u32 0 | u16 0 |
u16 0x0032 | u16 0 | u16 0xFFE0 | u32 0xFFFFEFFF`。

之后是 **12 条** 0x20 字节控制器记录，格式实测：

```
+0x00 u16 pad      0
+0x02 u16 length   0x0020
+0x04 u16 vendor   0x0E11   (Compaq)
+0x06 u16 device   0xB203   (flash controller，字节 03 b2)
+0x08 u32 flags    0
+0x0C u16 reg      0x0028   (FWH 写保护/块锁定)
+0x0E u16 value    0x00D0 / 0x00DC
+0x10 u32 value_hi 0
+0x16 u16 count    0x004F / 0x0026 / 0x0027
+0x18 u16 kind     0x0001
```

12 条的 `(offset, value, count)`：

```
0xFE030 D0 4F   0xFE04E DC 4F   0xFE0EE D0 26   0xFE238 D0 27
0xFE33C D0 26   0xFE3DC D0 27   0xFE47C D0 4F   0xFE49A DC 4F
0xFE51C D0 26   0xFE67A D0 27   0xFE77E D0 26   0xFE878 D0 27
```

**去重后的解锁序列：`config[0x28] <- 0xD0` 然后 `<- 0xDC`。**

`0x28` 在 Intel 82802 FWH 上是写保护/块锁定寄存器。这与 boot block 里
`out 0xCFC` 的解锁是同一条路径的两个实现。

> 记录**不是**定长数组：`0x20` 是记录内部的长度字段，记录本身从它前
> 两字节开始。必须按 `20 00 | 11 0e | 03 b2` 魔数定位，不能按步长跳。

### 6.5 boot block 的完整性判定

`0xF5088`：

```asm
mov esi, 0xFFEFFFEA
mov ecx, 0x504D4F43      ; "COMP"
cmp [esi], ecx
jne <recovery stubs at 0xF5101>
mov esi, 0xFFEFFFEE
mov ecx, 0x5141          ; "AQ"
cmp [esi], ecx
jne <recovery stubs>
mov bx, 1                ; 签名有效
...
cmp bx, 1
jne 0xF5101              ; 无效 -> 恢复链
; 有效才执行 Flash 解锁
```

**只有 `COMPAQ` 签名有效时才解锁 Flash 写保护。**
`0xFFFEA` 处实测就是 `COMPAQ`（6 字节），`0xFFFF0` 是
`EA 00 50 00 F0`（`jmp F000:5000`）。

### 6.6 恢复模式与冗余 ROM

```
0xFDF14  Compaq ProLiant Server System ROM Upgrade Process:
0xFDF47  This ProLiant Server requires a System ROM upgrade.
0xFDF7B  Insert ROMPAQ Diskette...
0xFDFE5  Booting ROMPAQ Diskette...
0xD73EA  ROMPAQ or DIAG disk found, Attempting Boot From Floppy Drive (A:)
0xD74D8  Insert ROMPAQ Diskette and press any key when ready.
0xBD89F  System will ONLY boot ROMPAQ Utility.
0xBC73B  REDUNDANT ROM ERROR: Primary ROM invalid.  Booting Backup ROM.
0xBC7A9  REDUNDANT ROM ERROR: Bootblock invalid.
0xBC83F  REDUNDANT ROM ERROR: Backup ROM invalid.
0xBC7F1  Redundant ROM Detected - This system contains a validated...
```

恢复介质是**软盘 `A:`**，所以 **iLO 虚拟软驱是合法入口**。

IPL 模块（`0xD7383`）的完整消息表顺次排布，可据此确认启动设备只有四项：

```
0xD7383  CQTBT1                           IPL 模块标记
0xD7391  CQHLIPL                          Hard-disk IPL
0xD7399  CQHNIPL                          Network IPL
0xD73A1  CQHIPL                           (第 3 个 IPL 变体)
0xD73A8  Attempting Boot From             + 紧跟设备名（无分隔）：
0xD73B6    Floppy Drive (A:)
0xD73CB    Hard Drive (C:)
0xD73DE    CD-ROM
0xD73E5    NIC
0xD73EA  ROMPAQ or DIAG disk found, Attempting Boot From Floppy Drive (A:)
```

设备名四个、没有第五个，再次印证 **P29 无 USB 引导**。
`0xD73EA` 那句说明 BIOS 会**主动探测软盘上的 ROMPAQ 签名并优先从 A: 启动**，
这也是虚拟软驱 + ROMPAQ 能在无人值守下生效的机制基础。
`readme.txt` 也印证冗余 ROM 的存在（"On systems without redundant ROM,
the current ROM image is backed up to `\cpqsystem\fwbackup\system`"）。

### 6.7 影子拷贝全表（7 处）

| 指令位置 | flash 源 | RAM 目标 | 大小 |
|---|---|---|---|
| `0xB1E96` | `0xF52000` | `0x80000` | 56 KB |
| `0xB1FFD` | `0xF38000` | `0x30000` | 40 KB |
| `0xB70D7` | `0xFA0000` | `0x30000` | 64 KB |
| `0xB7CDA` | `0xF9A000` | `0xEE000` | 8 KB |
| `0xD1676` | `0xFB0000` | `0x10000` | 64 KB |
| `0xDD47E` | `0xF8A000` | `0xC0000` | 32 KB |
| **`0xDCBE9`** | **`0xF7A000`** | 动态段 | **64 KB** |

ROM 扫描循环在 `0xB62C8`，只扫 RAM `C0000–EFFFF`
（`mov ax,0xC000; mov ds,ax; cmp [bx],0xAA55`），**不扫全 flash**。

`0x30000–0x37FFF` 是 32 KB 的 `FF`，但它是 `0xB1FFD` 的**目标**地址，
放在那里的 ROM 永远不会被读。

`0xDCBE9` 的指令字节：

```
66 BE 00 A0 F7 FF   mov esi,0xFFF7A000
66 B9 00 40 00 00   mov ecx,0x4000      (dwords = 64 KB)
FC                  cld
67 F3 66 A5         rep movsd
```

源地址与长度都是立即数，这是 PXE 的唯一注入点。

### 6.8 真实空槽

扣掉全部 7 处读取区间 + 3 个原有 option ROM 后：

```
0x00024  63 KB
0x224F8  86 KB   ← 首选（0x224F8..0x38000，与一切零重叠）
0x42024  63 KB   （起始处有 36 字节模块名字符串）
0xC5AD4  41 KB
0xE2E0F  52 KB
```

### 6.9 原厂 PXE

| 项 | 值 |
|---|---|
| 偏移 / 长度 | `0x7A000` / `0xF800` |
| PCI | `14E4:16A7`（Broadcom BCM5703S） |
| class | `0x020000` |
| 版本 | `HP Ethernet Boot Agent v6.2.11` / `UNDI PXE-2.1 (build 082)` |
| `PCIR` | `0x7A040`（**不是** `0x7A032` 那个垃圾） |

`0x7A032` 处另有一个 `PCIR`，vendor `0xA48D`、length `0x008D`，
是干扰项。判据：**vendor 非零 + length 在 0x18..0x40 + class 非零**。

网卡 NVRAM 侧（CP024810，2026 年补）：这份 BIOS PXE 就是 G3 的**唯一** PXE——
官方固件包对板载网卡（NC7781，`14E4:16A7/0E11:00CB`）从不提供 NVRAM PXE，只有
Boot Code 2.43 + IPMI 2.36。完整证据链见 `docs/NIC-CP024810.md`，解析工具
`tools/nic_fw.py`。
