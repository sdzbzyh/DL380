# PXE 现代化：用 iPXE 替换 2003 年的 Option ROM

本文回答两个问题：**能不能把原厂 PXE 换成 iPXE**，以及**换了之后怎么刷进去**。
结论来自对本仓库 `CPQP2901.92F` 的反汇编，偏移和容量都可复现。

先给结论：

> **能，而且改动面很小——只需要改两条立即数。**
> 原 PXE 在 flash `0x7A000`（63.5 KB），BIOS 通过一条 `rep movsd` 把它拷进
> ROM 窗口，而**拷贝源地址和长度都是硬编码立即数**。
> 把新 ROM 放进空闲槽 `0x224F8`（86 KB），改掉这两条立即数即可。
> **前提是先有一条能写 Flash 的路**——见 `docs/RECOVERY.md`。

---

## 1. 现状：原厂 PXE 是什么

| 项 | 值 |
|---|---|
| flash 偏移 | `0x7A000` |
| 长度 | `0xF800` = 63.5 KB |
| PCI 厂商/设备 | `14E4:16A7`（Broadcom BCM5703S） |
| 类别码 | `0x020000`（Ethernet） |
| 版本串 | `HP Ethernet Boot Agent v6.2.11` |
| UNDI 串 | `HP UNDI PXE-2.1 (build 082) v6.2.11` |
| 结构 | `PXENV+` @ `0x7E5A4` 和 `0x82E22`，`!PXE` @ `0x7AF2C` |
| 版权 | `Copyright (C) 2000,2003 HP` / `(C) 1997-2000 Intel` |

`PCIR` 结构在 `0x7A040`，字段全部实测：

```
5052 4349  (PCIR)
e4 14     vendor  0x14E4
a7 16     device  0x16A7
60 00     vpd
18 00     length 0x18
00        revision
02 00 00  class 0x020000
7c 00     image length 0x007C x 512 = 0xF800
0b 62     code revision 0x620B
00 80     indicator 0x8000
```

> **注意**：这个 ROM 里有 **两个** `PCIR`。一个在 `0x7A032`，字段是垃圾
> （vendor `0xA48D`、length `0x008D`）；真正的描述符在 `0x7A040`。
> `tools/optrom.validate_rom` 用「vendor 非零 + length 在 0x18..0x40 + class 非零」
> 来区分，已验证能正确选中 `0x7A040`。

**为什么它不好用**：PXE 2.1 只支持 TFTP。现代部署栈（HTTP Boot、
DHCP option 67 指向 URL、iSCSI 直启、IPv6）它一律不认。而且它
每次启动都弹 `Press F12 for network boot`，自动化部署很难受。

---

## 2. BIOS 怎么加载它：唯一的注入点

BIOS **不会**扫描整个 flash 找 Option ROM。它只扫描 RAM 的
`C0000–EFFFF`（循环在 `0xB62C8`）：

```asm
; 0xB62C8
mov ax, 0xC000
mov ds, ax
mov bx, 0
cmp [bx], 0xAA55        ; 找 55 AA
jne next
...
and esi, 0xFFFFC000     ; 16 KB 对齐
add esi, 0x4000
```

而 flash 里的内容要靠**一组硬编码的影子拷贝**送进 RAM。共 7 处：

| 指令位置 | flash 源 | RAM 目标 | 大小 | 内容 |
|---|---|---|---|---|
| `0xB1E96` | `0xF52000` | `0x80000` | 56 KB | 数据 |
| `0xB1FFD` | `0xF38000` | `0x30000` | 40 KB | 诊断文本/代码 |
| `0xB70D7` | `0xFA0000` | `0x30000` | 64 KB | 模块数据 |
| `0xB7CDA` | `0xF9A000` | `0xEE000` | 8 KB | Compaq option ROM |
| `0xD1676` | `0xFB0000` | `0x10000` | 64 KB | 模块数据 |
| `0xDD47E` | `0xF8A000` | `0xC0000` | 32 KB | ATI VGA |
| **`0xDCBE9`** | **`0xF7A000`** | 动态段 | **64 KB** | **网卡 PXE** |

网卡这一处是唯一有「可变长度」的，指令字节：

```
DCBE9  66 BE 00 A0 F7 FF     mov esi, 0xFFF7A000    <- flash 0x7A000
DCBEF  66 B9 00 40 00 00     mov ecx, 0x4000        <- 0x4000 dwords = 64 KB
DCBF5  FC                    cld
DCBF6  67 F3 66 A5           rep movsd
```

**源地址和长度都是立即数**，这就是注入点。目标段是运行时决定的
（BIOS 在 1 MB 往下扫一个空闲 ROM 窗口），不需要我们关心。

---

## 3. 往哪儿放：唯一可用的空槽

判断一个区域能不能放 ROM，不能只看它是不是 `FF`——还要看**有没有人读它**。
`0x30000–0x37FFF` 是 32 KB 的 `FF`，但它是一个影子拷贝的**目标**地址
（`0xB1FFD` 把 flash `0x38000` 拷到 RAM `0x30000`），放在那儿的 ROM 永远不会被读。

`tools/optrom.find_slots` 把所有已知读取区间扣掉后，得到：

| 偏移 | 大小 | 结论 |
|---|---|---|
| `0x00024` | 63 KB | 可用（但紧邻 ROM 头，留给签名较挤） |
| **`0x224F8`** | **86 KB** | **首选** |
| `0x42024` | 63 KB | 可用，但起始处有 36 字节模块名字符串 |
| `0x72645` | 30 KB | 偏小 |
| `0x93445` | 10 KB | 太小 |
| `0xC5AD4` | 41 KB | 可用 |
| `0xE2E0F` | 52 KB | 可用 |
| `0xF51CC` | 31 KB | 在 boot block 内，**不要动** |

**首选 `0x224F8`**：86 KB，连续 `FF`，与所有 7 处读取区间、3 个原有
option ROM 零重叠。iPXE 的 `tg3` ROM 通常 50–70 KB（压缩后），
86 KB 有充足余量。

> 体积约束：ROM 头部第 3 字节（`rom[2]`）是「512 字节块数」，
> 所以尺寸必须是 512 的倍数。而 `rep movsd` 要求长度是 4 的倍数——
> 512 的倍数天然满足，不构成额外限制。

---

## 4. 完整替换流程

```bash
# 1. 构建 iPXE PCI ROM（需要 gcc/nasm/make；tg3 是 14e4:16a7）
#    注意：要放进 BIOS 空槽的是 .rom（带 55AA/PCIR 的 PCI option ROM）。
#    .pxe 是没有 ROM 头的 NBP，只能被原厂 PXE 链式加载，千万别放进空槽。
git clone https://github.com/ipxe/ipxe.git
cd ipxe/src
make bin-x86_64-pcbios/14e416a7.rom
make bin-x86_64-pcbios/14e416a7.pxe   # 仅供刷机前链式预检，不要插入 BIOS

# 2. 校验它是不是合法的 option ROM
cd -
python3 - <<'PY'
import sys; sys.path.insert(0, "tools")
import optrom
rom = open("ipxe/src/bin-x86_64-pcbios/14e416a7.rom", "rb").read()
info = optrom.validate_rom(rom)
print(info)
PY
# 期望：size 不超过空槽 0x15B08，vendor/device = 0x14E4/0x16A7，class 为 Ethernet

# 3. 放进去 + 重定向拷贝指令
python3 - <<'PY'
import sys; sys.path.insert(0, "tools")
import optrom, cpqrom

img = bytearray(open("build/cn.bin", "rb").read())   # 或 stock.bin
rom = open("ipxe/src/bin-x86_64-pcbios/14e416a7.rom", "rb").read()

info = optrom.validate_rom(rom)
optrom.place_rom(img, rom, optrom.DEFAULT_SLOT)      # 0x224F8
optrom.retarget_nic_copy(img, optrom.DEFAULT_SLOT, info["size"])

open("build/ipxe.bin", "wb").write(img)
print("placed", info["size"], "bytes at", hex(optrom.DEFAULT_SLOT))
PY

# 4. 重新打包容器
python3 - <<'PY'
import sys; sys.path.insert(0, "tools")
import cpqrom
blob = open("cp005041/CPQP2901.92F", "rb").read()
_, chunks = cpqrom.unpack(blob)
img = open("build/ipxe.bin", "rb").read()
for i, ch in enumerate(chunks):
    ch.data = img[i * 0x10000:(i + 1) * 0x10000]
open("build/CPQP2901.92F.ipxe", "wb").write(cpqrom.pack(chunks))
PY
```

### 4.1 推荐路径：Actions 构建 + 自动打包（已落地）

沙箱里没有 `nasm/mtools` 时不要勉强本地构建 iPXE——仓库已经有
`.github/workflows/build-ipxe-bios.yml`，用 iPXE 官方 builder 容器按
**pinned commit** 构建 `14e416a7.rom`（同时构建 `.pxe/.lkrn` 供预检），
再调用 `tools/package_ipxe_bios.py` 完成插入与打包。手动等价命令：

> 实测：默认配置的 tg3 ROM 声明尺寸是 `0x16C00`（93,184 B），比 86 KB
> 空槽（`0x15B08`）大 4,344 B，**直接放不下**。workflow 因此使用一份
> 精简 profile（`config/local/general.h`）：保留 IPv4/DHCP/DNS/TFTP/HTTP/
> script/bzImage/PXE/iSCSI，去掉 FC/IB/AoE/HTTP-SAN、PNG/PEM/DER、
> ELF/MultiBoot 及一批管理命令。`.mrom` 不用——它的头部尺寸不含 payload，
> 在这台 BIOS 影子拷贝的路径上不能简单等同于整文件拷贝。

```bash
python3 tools/package_ipxe_bios.py \
  --rom ipxe/src/bin-x86_64-pcbios/14e416a7.rom \
  --ipxe-commit <构建用的 iPXE commit> \
  --outdir build/ipxe-bios-package
```

输出目录包含：修改后的 ROMPaq 容器 `CPQP2901.92F.ipxe`、扁平镜像
`ipxe-bios.bin`、插入的 ROM 原件、`CPQP2901.92F.stock` 回滚容器、
`manifest.json`（哈希/尺寸/差异范围）、原厂格式的 SoftPaq exe
`cp005041-ipxe.exe` 与 `SHA256SUMS.txt`。

`cp005041-ipxe.exe` 由 `tools/pack_softpaq.py` 生成：它保留原厂
`cpqstub` 和 ZIP 负载的全部 8 个文件与顺序，只把 ZIP 里的
`CPQP2901.92F` 换成修改版容器（其余文件逐字节照抄）。因为负载变了，
原厂 Authenticode 签名被清除（安全目录清零）并重算 PE 校验和，
所以它是**无签名**的原厂格式 exe，Windows 可能会提示未知发布者——
这是本地重打包的预期状态。它走的仍是原厂 Windows 安装路径
（`CPQSETUP.EXE` + `cpqftbl.sys`，仅 NT/2000/2003）；
没有可用 Windows 路径的机器应改用同一个 `CPQP2901.92F.ipxe`
容器走 ROMPAQ 恢复方式（`docs/RECOVERY.md`）。手动等价命令：

```bash
python3 tools/pack_softpaq.py \
  --container build/ipxe-bios-package/CPQP2901.92F.ipxe \
  --out build/ipxe-bios-package/cp005041-ipxe.exe
```

#### 放宽操作系统限制（`--relax-os`，新增）

上面那个默认 exe 走原厂安装路径时只认原厂的年代。调查
`cpqsetup.exe`/`cqsfbase.dll` 的反汇编后确认：真正的硬门槛在二进制里，
不在机器型号（型号检查仍原样保留）：

- `cpqsetup.exe` 函数 `0x4071f1`：`GetVersionExA` 后判断
  `wProductType==2`（NT）且 `dwMajorVersion>=5` 才返回“可安装”
  （VA `0x407247`/`0x407250`，短跳转 `jb` 在文件偏移 `0x7257`）。
- `cpqsetup.exe` 函数 `0x40d026`：只问 `wProductType==2`
  （VA `0x40d04a`，文件偏移 `0xd051` 的 `jne`）。
- `cqsfbase.dll` 函数 `0x100057c0`：`GetVersion` 后 `cmp $5,%al`，
  主版本 ≥5 才报告“NT≥5”（文件偏移 `0x57d0` 的 `jae`）。

有趣的是 XML 的 `prerequisites` 里 5.1（XP 客户端）本来就有，只是
没有 6.0/6.1。`--relax-os` 因此做三件可审计的事：把上面三处条件跳转
改成无条件跳转（`0x7x→0xEB`，逐字节核对原厂字节才敢改，对不上就
整包拒打）、给 XML 的 `<prerequisites>` 补 `nt`/`nt_x86-64` 的
6.1 与 6.0 行、给顶层 `<operating_systems>` 补两个有据可查的
NT 6.0 目录行（key/label 照抄 `cp023366.xml`：1134=
Server 2008 W32、1136=Server 2008 x64；Vista/7 的目录 key 在本仓库
无出处，**不编造**）。产物名 `cp005041-ipxe-relax.exe`，仍是无签名
原厂格式，ROM 与标准版同源。

范围说明（别过度解读）：包内 `cpqftbl.sys`/`cpqpsmi.sys` 仍是
32 位 NT5 时代驱动，所以**推荐目标是 XP x86 客户端**（这补的正是
“装系统那台机器是 XP 工作站却被服务器年代限制挡住”的场景）；
Vista/7 x86 的版本行与门补丁已放行，但驱动兼容性未经实测，
64 位客户端不要指望。手头只有 Linux 时仍优先 ROMPaq 恢复路径。

打包工具在写入前强制检查：ROM 必须有 `55AA`、头部 PCIR 指针、精确的
`14E4:16A7` + Ethernet class、声明尺寸 ≤ 86 KB 空槽；写入后强制检查：
与原厂镜像的差异只能落在空槽和 `0xDCBE9` 两条立即数内、原 PXE
（`0x7A000`）逐字节未动、槽尾仍是 `0xFF`、容器解包往返字节级一致。

**真正刷机前的安全门槛（不可跳过）**：

1. 先用同一构建的 `ipxe-14e4-16a7.pxe` 经原厂 PXE **链式加载**实际
   跑一遍——拿到 DHCP、能 HTTP 启动脚本、两个板载口（`.0/.1`）都
   试过。链式预检证明的是 “iPXE 本体 + UNDI 路径在这块卡上能跑”；
   它**不**覆盖 `.rom` 里的原生 tg3 驱动和 ROM 模式执行（BEV 入口、
   影子拷贝、解压桩）——那部分只能靠刷机后在试验机上验证（见
   `docs/AUDIT.md` A6）。有条件的话再用 `.lkrn` 补一次原生驱动测试。
2. 备份目标机当前 BIOS，并用 `tools/preflight_bios.py <dump>` 核对
   布局与打包依据的 P29 母版一致（日期字符串、拷贝立即数、空槽、
   原厂 PXE 哈希）；不通过就不要刷这个包（见 `docs/AUDIT.md` A5）。
3. 打包证明的是“这次写进去的字节就是被校验过的那一份”。以上都过
   再谈刷 Flash，且全程必须有不中断电源；刷前的 Windows 侧注意事项
   （管理员运行、放行老驱动签名提示、同版本是否被安装器跳过等）
   逐项列在 `docs/AUDIT.md`。

全过程的多轮第三方审查（构建→打包→cpqstub→cpqsetup→cqsfbase/驱动
→刷写→BIOS 识别→iPXE 运行→回退）见 `docs/AUDIT.md`。

**已成功构建的产物（Actions run 53090646334，artifact
`dl380-g3-ipxe-bios-package`，保留 90 天）**：

| 项 | 值 |
|---|---|
| iPXE commit | `280c195e4c592a4445d3f5d96b6465da7b5d03a4`（精简 profile） |
| ROM 声明尺寸 | 88,064 B（`0x15800`），距空槽上限还剩 776 B |
| ROM sha256 | `7dee5292bb9c232d1b89bcf7622d41873aaf8bc298bcad76a40dbef4eb9bb1c7` |
| 修改后容器 | `CPQP2901.92F.ipxe`，551,708 B，sha256 `cb64c375733ac8cf43acb72e80a7cc525245a1963c8a307900a22c02fe362369` |
| 扁平镜像 sha256 | `7450a2d6c63b5f1b44ab5e4d95cfc4099513e385848622db67fd84698002766f` |
| 与原厂差异 | 87,178 字节，全部落在空槽与 `0xDCBE9` 立即数内；原 PXE 未动 |
| 原厂格式 exe | `cp005041-ipxe.exe`，782,864 B，sha256 `ac400175e1399a40fe46f2f7b715d30c3bdc6de9fd45378fec6323e6aced832a`（run 53095087793；无签名，负载与上表容器一致） |
| 放宽 OS 版 exe | `cp005041-ipxe-relax.exe`，782,916 B，sha256 `eaa7b100c5f9ae26babcf694a6fd4286b608deb0f782f87fd595d1c42b0bb16a`（run 53095087793；同 ROM，`--relax-os`：3 处跳转补丁 + XML 补 NT 6.0/6.1 行） |

> 注意：run 53092373681 及更早的 exe（标准版 `6149bace…`、放宽版
> `6819e947…`）**不要再用**——那时打包器写的是 ZIP 相对偏移，
> cpqstub 按绝对偏移寻址会报 “A package definition file was not
> found. The file is not a valid Package.”。run 53095087793 已按
> 原厂约定改成文件绝对偏移，请用新构建并以 `SHA256SUMS.txt` 核对。

下载后先用 `sha256sum -c SHA256SUMS.txt` 核对，只从最新 run 的
artifact 下载（旧的坏构建 artifact 已删除），再按上面的安全门槛
做链式预检与 BIOS 预检，不要直接刷机。

**改完之后 `0xDCBE9` 处应该是**：

```
66 BE F8 24 F2 FF     mov esi, 0xFFF224F8    (flash 0x224F8)
66 B9 <size/4>        mov ecx, <块数>
FC
67 F3 66 A5           rep movsd
```

`retarget_nic_copy` 会自动写入并校验 `66 BE` / `66 B9` 两个前缀，
如果不是这个形状就报错，避免改错地方。

---

## 5. 风险与回退

| 风险 | 说明 | 缓解 |
|---|---|---|
| iPXE ROM 不是合法 option ROM | 缺 `55AA`、校验和不对 | `validate_rom` 在写入前就拒绝 |
| 误把 `.pxe` NBP 当 ROM 插入 | `.pxe` 没有 `55AA/PCIR`，BIOS 不会执行 | 插入只认 `.rom`；`.pxe` 只用于链式预检 |
| 放了但 BIOS 不认 | PCI ID 不匹配，或 class 不对 | 必须用 `14e4:16a7` 编译，或用 `--pci-id` 改 PCIR |
| 覆盖了 64 KB 但 ROM 只有 32 KB | 剩余部分是旧数据，可能被扫到 | 先用 `0xFF` 填满槽，再放 ROM |
| 想回退 | 原 ROM 就在 `0x7A000`，没被动过 | `restore_nic_copy()` 一条命令还原 |

**回退是免费的**：`place_rom` 只往 `0x224F8` 写，原 PXE 在 `0x7A000`
一个字节都没动。两条命令回到原厂状态，已验证字节级完全一致：

```python
optrom.restore_nic_copy(img)   # 0xDCBE9 的立即数恢复成 0xFFF7A000 / 0x4000
optrom.restore_slot(img)       # 0x224F8..0x38000 填回 0xFF
```

实测：放入 32 KB 测试 ROM 后共改动 32,772 字节（`0x224F8`–`0xDCBF2`），
两步还原后与 `stock.bin` **逐字节相同**。

---

## 6. 为什么必须先解决刷写

这一点必须说清楚，否则整个计划落不了地：

- 改 ROM 只是**准备镜像**，不会自动生效；
- 要让机器用上新 ROM，必须**把镜像写进 Flash**；
- 而第二台/第三台机器恰恰卡在「写不进去」上。

所以顺序只能是：

```
修好刷写通道（docs/RECOVERY.md）
        ↓
验证能写、能读回、能启动
        ↓
再考虑把 iPXE 写进去
```

反过来的顺序（先改 ROM、再想办法刷）风险高得多：改坏的 ROM 可能
连恢复模式都进不去，那时只能上编程器。

**如果不想动 Flash**，还有一条零风险的路：**iPXE 链式引导**。
把 iPXE 编译成 `.lkrn` 或 `.iso`，放进 iLO 虚拟介质或
现有的 FAT12 虚拟安装盘（`0x10000` 处那个 1.44 MB 卷），
启动时手工选它。功能上完全等价，只是多一步选择。
这条路的详细做法见 `docs/MODERNIZATION.md` 第 4 节。

---

## 7. 验证清单

刷之前：

```bash
python3 -m unittest tools.test_flashtbl tools.test_rompak -v
./build.sh --check
```

`selftest.py` 里的相关检查：

- `NIC ROM is the Broadcom PXE` —— 确认 `0x7A000` 仍是 `14E4:16A7`
- `NIC copy source is 0xFFF7A000` —— 确认 `0xDCBE9` 处仍是原厂立即数
- `the 86 KB hole survives` —— 确认 `0x224F8` 仍是空闲
- `localised build is still flashable` —— 确认本地化产物没破坏 flash 表

刷之后（在能启动的机器上）：

```
1. 自检时看 PXE 版本串是否变成 iPXE
2. 进 iPXE shell，确认能拿到 DHCP
3. 试一次 HTTP 启动（iPXE 支持，原厂 PXE 不支持）
```

---

## 8. 一句话总结

**注入点是一条 `rep movsd` 的两条立即数，落点是 86 KB 的空闲槽，
回退是免费的。** 技术上已经完全打通；唯一的前置条件是把
`docs/RECOVERY.md` 里的刷写通道先修好。

---

## 9. 别去找网卡侧的 PXE 更新（CP024810 结论）

自然会有人问：能不能直接升级网卡 NVRAM 里的 PXE，而不是动 BIOS？
对 DL380 G3 而言答案是**没有这回事**。CP024810（最后一个同时覆盖 G3 的
Broadcom 固件包）全解后确认：板载 NC7781（`14E4:16A7` 子系统 `0E11:00CB`）
在包里只有 Boot Code 2.43 和 ASF/IPMI 2.36 两个文件，官方版本表里 PXE 一栏
是 `n/a`，`PXE.config` 里也没有 16A7 的条目。G3 的 PXE 自始至终就是本节
上面那份 **BIOS 里的 Intel Boot Agent v6.2.11**——网卡 NVRAM 里从来没有
一份 PXE 可供更新。包里名字最像的 `PXE_SR_v3.2.2.bin` 是给 BCM5701 的
NC6770/NC7770 的（PCIR `14E4:1645`），不要错配。

所以 PXE 现代化只有本文件这条 BIOS 路线。网卡固件的完整证据链与刷写
风险见 `docs/NIC-CP024810.md`，文件级解析/提取用 `tools/nic_fw.py`。
