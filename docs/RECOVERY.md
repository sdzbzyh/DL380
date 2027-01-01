# 第二台机器：不依赖官方更新程序的固件刷新

本文回答两个问题：**能不能绕开官方更新程序，把第二台（无显示的）DL380 G3 刷成新版 ROM；
如果能，具体怎么做。** 所有结论都来自对本仓库中 `CPQP2901.92F` 的反汇编，偏移可复现。

先给结论：

> **能，但"绕开"的层次和直觉不同。**
> 官方更新程序 `cpqsetup.exe` 从来就不是刷写器——它只是把 ROM 镜像交给 BIOS 自己的
> flash 描述符表去执行。**刷写逻辑在 BIOS 里，不在 Windows 里。**
> 因此真正要绕开的是"在 Windows 里加载两个未签名内核驱动"这一步，
> 而 BIOS 侧需要的全部信息（解锁序列、块几何）都已在下面解出。

---

## 1. 为什么第二台刷不进去（先确认病因）

用户描述：第二台首次上电无显示，需要强制关机（不断市电）再触发才显示、能过自检；
但用正常机的官方系统/程序/流程**无法更新它的固件**。

从 ROM 反汇编看，这组症状指向 **BIOS 与 Flash 的"冷启动状态"不一致**：

1. BIOS 判断自己是否完整的依据只有一条——`COMPAQ` 魔数：

   ```asm
   ; boot block, 0xF5088
   mov esi, 0xFFEFFFEA
   mov ecx, 0x504D4F43        ; "COMP"
   cmp [esi], ecx
   jne <recovery>             ; 不匹配 -> 走恢复分支
   mov esi, 0xFFEFFFEE
   mov ecx, 0x5141            ; "AQ"
   cmp [esi], ecx
   jne <recovery>
   mov bx, 1                  ; 签名有效
   ...
   cmp bx, 1
   jne 0xF5101                ; bx != 1 -> 恢复 stub 链
   ; bx == 1 才会执行 Flash 写保护解锁：
   mov eax, 0x800020B0
   out 0xCF8, eax             ; PCI 0:0x00.0 配置 0x20B0?
   ...
   or  al, 1
   out 0xCFC, eax
   ```

   **关键：只有签名有效时才解锁 Flash 写保护。** 解锁寄存器是 `0x28`
   （见第 3 节），写错或没写进去，Flash 就是只读的。

2. 首次上电不显示、二次上电才显示，是 **FWH 上电复位时序 / NVRAM 初始化**
   的典型表现。这种情况下 BIOS 能跑，但 Flash 控制器处于锁定态，
   所以**任何刷写器都写不进去**——包括官方 `cpqsetup.exe`。
   这正好解释了"正常机的官方流程对它无效"。

3. 机器里还有一套 **冗余 ROM**。BIOS 自带这些消息：

   ```
   0xBC73B  REDUNDANT ROM ERROR: Primary ROM invalid.  Booting Backup ROM.
              - run ROMPAQ to correct error condition
   0xBC7A9  REDUNDANT ROM ERROR: Bootblock invalid.
              - contact HP Representative
   0xBC83F  REDUNDANT ROM ERROR: Backup ROM invalid.
              - run ROMPAQ to correct error condition
   0xBC7F1  Redundant ROM Detected - This system contains a validated...

   （每条消息在 ROM 里是一个完整的 ``\r\n`` 分隔字符串）

   `readme.txt` 也印证：*"On systems **without** redundant ROM, the current ROM
   image is backed up to `\cpqsystem\fwbackup\system`."* —— 有冗余 ROM 的机型
   不做文件备份，因为 ROM 里已经有两份。

所以第二台的正确做法不是"再试一次官方刷写"，而是**进入 BIOS 自带的恢复模式**
（它明确支持从软盘引导 ROMPAQ），或者**从硬件层面写 Flash 芯片**。

---

## 2. 三条可行路径（按推荐顺序）

### 路径 A — 用 BIOS 自带的 ROMPAQ 恢复模式（不需要官方程序，不需要 Windows）

BIOS 里有完整的一条恢复引导链，字符串和代码都在：

```
0xFDF14  Compaq ProLiant Server System ROM Upgrade Process:
0xFDF47  This ProLiant Server requires a System ROM upgrade.
0xFDF7B  Insert ROMPAQ Diskette...
0xFDFE5  Booting ROMPAQ Diskette...
```

以及主 BIOS 里的启动选择消息：

```
0xD73EA  ROMPAQ or DIAG disk found, Attempting Boot From Floppy Drive (A:)
0xD74D8  Insert ROMPAQ Diskette and press any key when ready.
0xBD89F  System will ONLY boot ROMPAQ Utility.
```

**恢复介质是软盘 `A:`。** 这一点很重要：它意味着

- **iLO 的虚拟软驱（Virtual Floppy）就是合法介质**，因为 BIOS 看到的仍然是 `A:`。
  这是唯一能对"无显示、无本地软驱"的机器做刷写的正常通道。
- 介质内容可以自己构造（见第 4 节），不必须是 HP 官方盘。

**操作步骤（第二台）：**

1. 在正常机上准备 iLO 虚拟软驱镜像（1.44 MB FAT12）。
   `tools/mkflash.py` 已经能做这件事，把刷写器和 ROM 镜像放进去即可：

   ```bash
   python3 tools/mkflash.py --freedos <你的 FreeDOS 引导盘>.img \
       --payload CPQP2901.92F build/CPQP2901.92F.cn \
       --flasher FLASH.BAT \
       --out build/recovery.img
   ```

2. 通过 iLO 的 Virtual Floppy 挂载 `recovery.img`（iLO 1.96 支持，
   网页 Remote Console 里就有；也可以用 `ilo_config.py` 或 CLP 脚本化）。

3. 冷启动第二台，进恢复模式。触发条件从代码看是 `COMPAQ` 签名校验失败
   **或** 冗余 ROM 判定主 ROM 无效。如果机器还能自检，可以在 RBSU 里
   把启动顺序改成软盘优先，效果等价（BIOS 会打印 `Booting ROMPAQ Diskette...`）。

4. 恢复模式下的刷写会同时修复**主 ROM 和备份 ROM**。刷完断电、再上电。

> **注意**：如果第二台的 iLO 也不通（首次上电才有反应的那种），
> 路径 A 就走不通，直接看路径 C。

### 路径 B — 自己写一个刷写器（已解出全部必要信息）

这是本仓库新增能力的重点。`tools/flashtbl.py` 把 BIOS 内部的 flash 描述符表
解出来了，所以可以完全不用 `cpqsetup.exe`：

```python
import sys; sys.path.insert(0, "tools")
import flashtbl
img = open("build/cn.bin", "rb").read()

for vendor, device, reg, value in flashtbl.unlock_sequence(img):
    print(f"PCI {vendor:04x}:{device:04x} config[{reg:#04x}] <- {value:#04x}")
# PCI 0e11:b203 config[0x28] <- 0xd0
# PCI 0e11:b203 config[0x28] <- 0xdc

print(flashtbl.verify_image(img))   # [] 表示可以刷
for line in flashtbl.plan_flash(img):
    print(line)
```

**已经确证的刷写前提：**

| 项 | 值 | 来源 |
|---|---|---|
| Flash 控制器 | PCI `0E11:B203`（Compaq） | 0xFE030 / 0xFE050 记录 |
| 解锁寄存器 | PCI 配置空间 `0x28` | 同上 |
| 解锁值 | `0xD0` 然后 `0xDC` | 同上 |
| 颗粒 | Intel 82802AC FWH，1 MiB | 容器 16×64 KB |
| 块大小 | 64 KB | `CPQSFP29.CFG` `flash_block_size=0x10`（16 扇区） |

`0x28` 在 Intel 82802 上是 **BIOS 写保护 / 块锁定寄存器**，
`0xD0`/`0xDC` 是解锁写。这与 boot block 里的 `out 0xCFC` 序列是同一件事的
两条实现路径。

用这套信息可以在任何有 PCI 访问能力的环境里写刷写器：

- FreeDOS 下的 16 位程序（`out 0xCF8/0xCFC` + `int 15h` 或直接写 FWH 窗口）；
- Linux 下用 `/dev/mem` 或 `setpci`；
- UEFI Shell 下的 `mm`/`pci` 命令。

**Linux 下最快的验证方式（在第二台能启动到 Linux 的前提下）：**

```bash
# 1. 解锁
setpci -s 00:00.0 28.l        # 先读，确认原值
setpci -s 00:00.0 28.l=d0
setpci -s 00:00.0 28.l=dc

# 2. 写 Flash（FWH 在 0xFFF00000 起的 1 MiB）
dd if=cn.bin of=/dev/mem bs=65536 skip=0 seek=$((0xFFF00000/65536)) conv=notrunc

# 3. 读回校验
dd if=/dev/mem bs=65536 count=16 skip=$((0xFFF00000/65536)) | sha256sum
```

> `CONFIG_STRICT_DEVMEM` 控制能否直接写 `/dev/mem` 的高端地址；
> 老内核（2.6/3.x）默认允许。这正好适合 G3 时代的机器。

### 路径 C — 硬件层面写 Flash（最后的保险）

第二台能自检说明 CPU/内存/PCI 都在工作，但**首次上电无显示**意味着
有某个上电时序问题。如果 A、B 都不通，只能：

1. 找到主板上的 FWH 芯片（Intel 82802AC，8 Mbit，32-pin PLCC 或 40-pin TSOP）；
2. 用 SOIC/PLCC 测试夹 + CH341A 之类的编程器离线读写；
3. 直接烧入 `build/cn.bin`（1 MiB 完整镜像），或用备份 ROM 的内容。

这也是**第三台机器唯一可能的救法**（见第 6 节）。

### 路径 D — 只读全片读出（先读原片，再谈刷写）

先回答一个问题：**原厂工具能把当前 BIOS 全片读成文件吗？不能。**

- BIOS 侧（Online ROM Flash / ROMPaq）：冗余 ROM 机型（G3）的备份
  形式是**另一块 ROM 银行**（RBSU `Advanced Options → ROM
  Selection` 可切换查看两银行版本），刷写时新镜像先写备份银行、
  成功后接管；官方说明里“把当前 ROM 备份到
  `\CPQSYSTEM\FWBACKUP\SYSTEM`”只适用于**没有冗余 ROM**的系统，
  而且那是刷写过程中的副产物，没有“只读不刷”的导出模式。灾难恢复
  模式的 ROMPaq 更是明确不写软盘保存原镜像。
- iLO 1 侧：只有固件**上传刷写**和版本显示，没有把当前固件（主机
  BIOS 或 iLO 自身）下载成文件的功能。iLO 的角色是通道——**虚拟
  软驱**，不是读出器。

所以补一个只读读出器，原理是 FWH 窗口在 `0xFFF00000`（1 MiB）本就
可读，写保护锁的只是擦除/编程。`tools/BIOSDUMP.COM`（源码
`tools/dosreader.S`）是为此写的小程序：DOS 下自己切一次保护模式，
每块读 16 KiB 回实模式写盘，循环 64 块出 1 MiB 的 `BIOSDUMP.BIN`。
**构造上只读**：没有解锁序列、从不向 ROM 窗口写；最坏是死机复位，
伤不了 Flash。已在 Unicorn 里对已知模式全片验证（`tools/
emulate_dosreader.py`，同时抓出两个真机必崩的 bug 并修复），但未在
真机跑过，第一次运行请在能复位到场的情况下做。

**目标机上不需要 Python**，全部用系统自带的东西：

第一步（Windows 里，什么都不刷）：管理员 cmd 运行
`tools/collect_info.bat`（纯批处理，仓库里取），它收集
`C:\CPQSYSTEM` 目录清单、已往的 `CPQSETUP.LOG`（如果有）、
`FWBACKUP` 内容（G3 大概率没有）到 `C:\DL380INFO`；另外记下两处
显示信息：RBSU 里主/备份 ROM 的日期版本、以及已跑通的新 exe 安装器
对话框顶部的当前 ROM 日期（**不要点 Install**）。把 `C:\DL380INFO`
拷到 iLO 虚拟软驱 A: 或网络共享带回。

第二步（DOS 读出）：在正常机上用 `tools/mkflash.py` 把读出器做进
FreeDOS 启动盘镜像：

```bash
python3 tools/mkflash.py --freedos <FreeDOS启动盘>.img \
    --payload BIOSDUMP.COM tools/BIOSDUMP.COM \
    --flasher "BIOSDUMP.COM" --out build/dump.img
```

把 `build/dump.img` 挂到 iLO 虚拟软驱，冷启动第二台（RBSU 里把
软盘设为第一启动项），DOS 会自动运行读出器，屏幕上每块一个点，
64 个点后显示 `DONE: BIOSDUMP.BIN`。然后从 iLO 断开虚拟软驱，
检查镜像文件里多出 `BIOSDUMP.BIN`（1,048,576 字节）——iLO 1 的
虚拟软驱写回镜像文件，断开后应已落盘。把这个文件带回正常机，用
`tools/preflight_bios.py BIOSDUMP.BIN` 核对布局假设（A5）；它接受
裸 1 MiB 镜像或 `.92F` 容器。

判读要点：读出后能回答三件事——这台机器的 BIOS 到底是哪个日期版本
（P29 就 `09/15/2004`，若更晚则包的母版不对，要以它的镜像为母版重
打包）；关键立即数位置和空槽是否还是原厂布局；两张 flash 表是否
自洽。这正是“能开机但写不进去”的机器最该先拿到的数据——写不进去
的原因（签名区差异、银行状态、版本不符）多半在片子里看得见。

> 注意：读出的是**当前活动银行**映射到的 1 MiB 窗口。若第一步查到
> 主/备份银行版本不同，需要第二份内容，在 RBSU 里切到另一银行再读
> 一次（切换本身只读、可逆），两份都带回。

---

## 3. Flash 描述符表：完整解码结果

这一节是所有离线刷写方案的技术依据。源码：`tools/flashtbl.py`。

### 3.1 驱动怎么找到表

`cpqftbl.sys`（"ProLiant Flash Table Driver"）做且只做一件事：

```asm
; cpqftbl.sys, 文件偏移 0x894
6a 09            push 9                 ; 8 字节签名 + NUL
68 5c 08 01 00   push 0x1085c           ; "$CPQFLSH"
57               push edi               ; 映射窗口
57               push [ebp+8]           ; 设备扩展
e8 ...           call <扫描签名>
```

扫描范围是物理 `0x10000 .. 0xFFFFF`（传统 1 MB 窗口）。镜像里两处表都在这个范围内：

| 镜像偏移 | 运行时地址 | 内容 |
|---|---|---|
| `0xDE10F` | `0xDE10F` | 基础 ROM 表 |
| `0xF4F51` | `0xF4F51` | P29 表（`$` 是前一条 `jmp` 的最后一字节） |

### 3.2 表结构

```
+0   char[8]  "CPQFLSH\0"
+8   u32      entry count      基础表 = 6，P29 表 = 2
+12  u32      reserved = 0
+16  char[10] 日期，无终止符，"08/11/1977"
+26  u32      物理指针：0xFFFFE000 / 0xFFFFE44C
```

指针指向 FWH 顶部的 NVRAM 页（`0xFFFFE000` 是 4 GB 空间最后 8 KB）。
映射回镜像：`ptr - 0xFFF00000` = `0xFE000` / `0xFE44C`。

### 3.3 描述符块

```
0xFE000  +0x00 u16  0x0031      块标签
         +0x02 u16  0x0014      子标签
         +0x04 u32  0
         +0x08 u16  0
         +0x0A u16  0x0032      NVRAM 指针记录
         +0x0C u16  0
         +0x0E u16  0xFFE0
         +0x10 u32  0xFFFFEFFF  NVRAM 页物理地址
         +0x12 ...  控制器记录
```

### 3.4 控制器记录（0x20 字节，共 12 条）

```
+0x00 u16  pad          0
+0x02 u16  length       0x0020
+0x04 u16  vendor       0x0E11  (Compaq)
+0x06 u16  device       0xB203
+0x08 u32  flags        0
+0x0C u16  reg          0x0028  (FWH 写保护/块锁定)
+0x0E u16  value        0x00D0 / 0x00DC
+0x10 u32  value_hi     0
+0x16 u16  count        0x004F / 0x0026 / 0x0027
+0x18 u16  kind         0x0001
```

12 条记录全部实测：

| 偏移 | value | count |
|---|---|---|
| `0xFE030` | `0xD0` | `0x4F` |
| `0xFE04E` | `0xDC` | `0x4F` |
| `0xFE0EE` | `0xD0` | `0x26` |
| `0xFE238` | `0xD0` | `0x27` |
| `0xFE33C` | `0xD0` | `0x26` |
| `0xFE3DC` | `0xD0` | `0x27` |
| `0xFE47C` | `0xD0` | `0x4F` |
| `0xFE49A` | `0xDC` | `0x4F` |
| `0xFE51C` | `0xD0` | `0x26` |
| `0xFE67A` | `0xD0` | `0x27` |
| `0xFE77E` | `0xD0` | `0x26` |
| `0xFE878` | `0xD0` | `0x27` |

`0xD0`/`0xDC` 成对出现（`0xD0` 先、`0xDC` 后），是**先解锁、再确认**的模式。
`count` 的不同值（0x26/0x27/0x4F）对应不同的 Flash 区域或保护范围。

---

## 4. 恢复介质的具体构造

`tools/mkflash.py` 已经能生成 1.44 MB FAT12 引导镜像。它从你提供的 FreeDOS
镜像里取引导扇区和内核，然后写入：

- `AUTOEXEC.BAT`（自动执行刷写器）
- 刷写器脚本（`--flasher`）
- ROM 镜像（`--payload`）
- `SHA256.TXT`（清单，供现场核对）

```bash
python3 tools/mkflash.py \
    --freedos freedos-boot.img \
    --payload CPQP2901.92F build/CPQP2901.92F.cn \
    --flasher FLASH.BAT \
    --out build/recovery.img \
    --label DL380BIOS
```

`FLASH.BAT` 的内容取决于你用哪条路径：

- **路径 A（BIOS 恢复模式）**：BIOS 自己会从 A: 引导并运行恢复流程，
  `AUTOEXEC.BAT` 只要保证 ROM 文件在盘上、且有能识别它的刷写器。
- **路径 B（自建刷写器）**：把 16 位刷写器放进盘里，`FLASH.BAT` 直接调用。

> **镜像体积**：`build/CPQP2901.92F.cn` 是 537,853 字节，1.44 MB 软盘装得下。
> 但如果要同时放 FreeDOS 内核 + 刷写器，剩余空间约 800 KB，够用。

---

## 5. 校验：刷之前必须过的检查

`flashtbl.verify_image()` 检查四条不变量，任一不过就不该刷：

| 检查 | 位置 | 破坏后果 |
|---|---|---|
| `COMPAQ` 签名 | `0xFFFEA` | boot block 走恢复分支，机器只能进 ROMPAQ |
| 复位向量 `EA 00 50 00 F0` | `0xFFFF0` | 无法启动 |
| 两处 `CPQFLSH` | `0xDE10F` / `0xF4F51` | 官方驱动/后续刷写找不到表 |
| boot block 非空白 | `0xF0000` | 变砖 |

对当前构建产物：

```
$ python3 -c "import sys;sys.path.insert(0,'tools');import flashtbl;print(flashtbl.verify_image(open('build/cn.bin','rb').read()) or 'OK')"
OK
```

---

## 6. 第三台机器（能上电、始终无显示）

第三台**连自检都过不了**，所以路径 A/B 都不适用——它需要先能显示。
按 BIOS 代码，无显示可能来自：

1. **VGA Option ROM 没被执行**。VGA 的加载点是：

   ```
   0xDD47E:  mov esi,0xFFF8A000   ; flash 0x8A000
             mov edi,0xC0000       ; RAM 0xC0000
             ecx=0x2000 dwords     ; 32 KB
   ```

   `0x8A000` 是 ATI Rage XL 的 VBIOS（PCI `1002:4752`）。如果这段被破坏，
   或 `0xDD47E` 处的拷贝指令被改，就没有任何显示输出。

2. **CPU 不被支持**。BIOS 明确说：

   ```
   0xBD87A  Unsupported Processor Detected
   0xBD89F  System will ONLY boot ROMPAQ Utility.
   ```

   这时它**故意不给正常显示**，只走 ROMPAQ。

3. **上电时序**（与第二台同源，但更严重）。

**诊断建议（按成本排序）：**

1. **听/看 POST 指示灯**：G3 前面板有健康灯和 UID 灯，iLO 也有日志。
   先确认它到底走到哪一步。
2. **接串口**：G3 支持把 console 重定向到串口（RBSU 里 `BIOS Serial Console`）。
   如果串口有输出，说明 BIOS 在跑，只是 VGA 没起来——那就只修 VGA 路径。
3. **最小化配置**：拔掉所有 PCI 卡、只留一条内存、不接硬盘。
   G3 对内存插槽顺序敏感（必须从 slot 1 开始）。
4. **离线读 Flash**：用编程器读 `0x8A000` 那 32 KB，和 `stock.bin` 的
   `[0x8A000:0x92000]` 逐字节对比。这是唯一能确诊"VGA ROM 是否完好"的方法。
5. **如果 VGA ROM 坏了**：离线烧回 `build/cn.bin` 的对应区间，或整片重烧。

---

## 7. 与 PXE 现代化的关系

第二台/第三台的刷写通道打通之后，才能谈"把 PXE 换成 iPXE"。
理由很直接：**任何需要写 Flash 的改动，都要先有一条能写进去的路。**

PXE 替换的机制已经验证通过（见 `docs/PXE.md`）：

- 原 PXE 在 flash `0x7A000`，64 KB，PCI `14E4:16A7`（Broadcom BCM5703S）；
- 加载点是 `0xDCBE9` 的两条立即数（源地址 + 长度），改掉即可指向新位置；
- 空闲槽 `0x224F8`–`0x37FFF`（86 KB），与所有已知读取区间零重叠。

所以顺序是：**先修好刷写通道 → 再用它把 iPXE 写进去 → 再验证 PXE 启动。**
反过来的顺序（先改 ROM 再想办法刷）风险高得多，因为改坏的 ROM
可能连恢复模式都进不去。

---

## 8. 操作清单（第二台）

```
准备（在正常机上）
  [ ] 备份当前 ROM：collect_info.bat 先收（若有 FWBACKUP/LOG），再用 BIOSDUMP.COM 路径 D 全片读出 → 存 sha256
  [ ] 构建目标镜像：./build.sh → build/CPQP2901.92F.cn
  [ ] 校验：flashtbl.verify_image(img) 必须返回 []
  [ ] 制造恢复盘：mkflash.py → build/recovery.img

刷写（在第二台上）
  [ ] 确认 iLO 可达（Virtual Floppy 是首选通道）
  [ ] 挂载 recovery.img
  [ ] 冷启动，观察是否出现 "Insert ROMPAQ Diskette..."
  [ ] 刷写，等待完成提示
  [ ] 断电（拔电源线 30 秒），再上电
  [ ] 进 RBSU 确认 ROM 日期已变

失败时
  [ ] 不要反复冷启动——会磨损 FWH
  [ ] 如果还能进恢复模式，重试
  [ ] 否则转路径 C（编程器）
```

---

## 9. 一句话总结

官方更新程序只是一层壳，**真正的刷写能力在 BIOS 的 flash 描述符表里**，
而那张表已经被完整解出（控制器 `0E11:B203`、解锁寄存器 `0x28`、
解锁值 `0xD0`/`0xDC`）。所以第二台完全可以不依赖官方程序刷写；
优先用 **iLO 虚拟软驱 + BIOS 自带 ROMPAQ 恢复模式**，这条路不需要
机器有显示、不需要本地软驱、也不需要 Windows。
