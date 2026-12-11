# DL380 G3 固件现代化：思路与路线图

目标不是把 2004 年的 BIOS 变成 UEFI（硬件层面做不到，见第 4 节），而是
**让这台仍然能用的机器在现代环境里可维护、可远程管理、可重复部署**。

先给结论：真正值得投入的有三件事，按性价比排序：

1. **构建可重复的离线刷写链路**（不再需要 Windows NT/2003）——投入小、当天见效；
2. **把 iLO 从“浏览器里点 applet”迁移到脚本/基础设施即代码**——投入小，长期收益最大；
3. **把 ROM 分析成果做成工具链**（镜像解包/校验/重建已经完成）——为后续任何
   固件级改动打地基。

底层 BIOS 的“现代化”（替换 PEI、加 Option ROM、改启动流程）技术上可行但风险极高，
放在最后并单列风险。

---

## 1. 刷写链路的现代化（第一优先）

### 1.1 现状

- BIOS 包：只有 DOS/Win32 刷写器（`cpqsetup.exe` + 两个无签名 `.sys` 驱动），
  在 64 位 Windows 上加载不了，Windows 7 之后基本没戏。
- iLO 包：README 自己说这是**软盘镜像**方式（ROMPaq diskette），
  机器没有软驱就卡死了。

### 1.2 可行路径

**BIOS：用 ROM 内容构造可被 ROMpaq/EROMPAQ 识别的介质**

`tools/` 现在能解出 1 MiB 镜像，也能无损重打包。历史上 HP 的离线更新介质
本质就是“带 `.BIN` + `.SIG` 的 DOS 启动盘”。可行的落地方案：

| 方案 | 做法 | 风险 |
|---|---|---|
| A. FreeDOS U 盘 | 解出 BIOS 镜像 → 放进 FreeDOS 启动盘 → 用 `EROMPAQ.EXE`/`ROMPAQ.EXE` 刷 | 低，需确认 P29 对应的离线刷写器版本 |
| B. SmartStart / Firmware Maintenance CD | 用官方 ISO 的 `\rom\` 目录替换成自己构建的镜像 | 低 |
| C. 冗余 ROM 热切换 | DL380 G3 有双 Bank，先刷备用 Bank，切换验证后再刷主 Bank | 需要先搞清 maintenance switch 与 bank 选择逻辑 |

注意：G3 时代 BIOS 包不像后来的 `sp*.exe` 那样附带 `ROM.CAB`/`.sig`，
所以 **A/B 两个方案都要先确认刷写器是否校验签名**——P29 是 2004 年的包，
按当时 HP 的做法 ROMpaq 一般只校验 ROM 内的校验和，不做公钥签名。这一点
必须在真机上用“刷完立刻读回”的方式验证，或者先拿备用 ROM 单元做实验。

**iLO：完全不必碰 Windows**

iLO 1.96 支持 SMASH CLP（SSH，1.60 引入）和 RIBCL/XML（web + `locfg.pl` +
`hponcfg`）。现代做法：

```bash
# 通过 web 界面直接上传 ilo196.bin（1.96 自带这个页面），或：
perl locfg.pl -s <ilo-ip> -f get_config.xml -u admin -p '******'
```

`locfg.pl` 只依赖 Net::SSLeay / IO::Socket::SSL，可以在任何现代 Linux 上跑；
但 iLO 1 只支持 SSLv3 级别的协议，OpenSSL 3.x 默认拒绝，需要用
`-legacy`/`SECLEVEL=0` 或在中间放 `stunnel` 做 TLS 1.2↔SSLv3 的桥接。
这条链路值得优先做，因为它把“按下 F8 进 RBSU 敲键盘”变成脚本。

### 1.3 需要先验证的两个未知

1. P29 的 ROM 镜像末尾/页脚是否有 BIOS 自己的校验和（Compaq 的 `$ROM`/`CPQ`
   结构），刷写器是否会拒绝“校验和不对”的镜像；
2. iLO 1 的 web 上传口是否仍然接受未签名镜像（1.96 已经会拒绝把 iLO 2 固件
   刷进 iLO 1，说明它至少做**机型匹配**校验，但未必做签名校验）。

这两点都能用现有文件在真机上低成本验证（先刷 iLO，失败可回滚；BIOS 先用备用 Bank）。

### 1.4 顺带该做的两件小事

- **先备份**：上机前用 `cpqrom.py` 把当前 ROM 解出来存一份，并记录 sha256；
  这样任何后续改动都有基线可回滚。
- **确认冗余 ROM 的 Bank 选择逻辑**：G3 用 maintenance switch（1/5/6）切 Bank，
  先用“刷备用 Bank → 切换启动 → 读回验证 → 再刷主 Bank”的流程，
  把一次刷写风险降为两次可回滚的小步。

---

## 2. iLO 的现代化（第二优先）

iLO 1.96 的能力边界（按 1.96 的 release notes 与文档）：

| 能力 | iLO 1.96 状态 | 现代化建议 |
|---|---|---|
| CLP over SSH | 有（1.60+） | 用 `ssh hpiLO@<ip>` 做脚本化电源/会话操作 |
| RIBCL/XML | 有 | `locfg.pl` + 模板化 XML，纳入 Ansible/Terraform |
| 虚拟介质 | 有（需 Advanced License，1.91 起支持 DVD） | 替代光驱装系统，注意 URL 长度上限 80 字符 |
| Virtual Serial Port | 有 | 配合 `ser2net`/`socat` 做带外串口日志 |
| IPMI | **仅 1.5**（iLO 2 才是 2.0） | `ipmitool` 可用基础命令，别指望 SOL |
| 远程控制台 | Java applet + 老 ActiveX | 用 1.96 的 “Remote Console Computer Lock”，否则只能老浏览器/虚拟机 |
| HTTPS | SSLv3/RSA，无 TLS 1.2 | 不要暴露到公网；或在前面加反向代理 |
| SNMP | v1/v2c | 只读、独立 VLAN |

落地建议（按顺序）：

1. **隔离网段**：iLO 单独 VLAN，只允许跳板机访问，禁公网；
2. **TLS 终结**：`stunnel`/`nginx stream` 把 9443 包一层 TLS 1.2，现代浏览器
   不能用 SSLv3 直接连；
3. **配置即代码**：把网络、用户、SNMP、日志目标写成 RIBCL XML 模板，
   用 `locfg.pl` 或 `hponcfg` 下发；仓库里放 `ilo/config/*.xml`；
4. **监控**：`ipmitool -I lanplus` 不行就 `-I lan`，采集风扇/温度/电源；
   或者用 SNMP 轮询 iLO 的 MIB；
5. **远程控制台**：只在需要时用一台隔离的旧浏览器/虚拟机，或者直接放弃图形
   控制台，用 VSP + 串口重定向代替（G3 的 BIOS 支持串口重定向到 iLO VSP）。

---

## 3. 操作系统的现实约束

DL380 G3 是**纯 32 位**平台（Xeon DP + ServerWorks GC-LE，无 EM64T 的早期型号），
这会直接决定“现代化”能走到哪一步：

- **Debian 12 (bookworm) i386**：最后一个有官方 i386 安装器的版本，
  安全支持到 2028-06（LTS），是这台机器最省心的选择。**不要升 Debian 13**。
- **Alpine Linux x86 (32-bit)**：仍在维护，内核新、体积小，适合做
  “只跑 SSH/监控/容器”的精简节点。注意 Alpine 的 32 位用户空间对新内核的
  驱动覆盖要实测（尤其 `cciss`/`hpsa` 与 Broadcom 网卡）。
- **Smart Array 5i 的坑**：`cciss` 驱动在 Linux 4.14 被移除，`hpsa` 从 4.13 起
  才接管 5i。Debian 12 的内核（6.1）用 `hpsa` 可以识别 5i，但需要确认
  固件版本；如果不行，退回 Debian 11 或给内核加 `hpsa_allow_any=1`。
- **64 位**：G3 的 Xeon DP 是 Nocona 之前的核心，不支持 x86-64，
  没有“装 amd64”这条路。

推荐的现代化 OS 栈：

```
Debian 12 i386 (最小安装)
 ├── openssh-server + 仅密钥登录
 ├── ipmitool / freeipmi（iLO 1.5）
 ├── prometheus node_exporter + smartctl_exporter
 ├── chrony / systemd-timesyncd
 └── 容器：不推荐（32 位 + 老内核，跑 podman 收益低、风险高）
```

如果目标是“把这台机器变成实验室里的可复现节点”，更现实的做法是
**把它当作裸机实验平台**（BIOS/固件研究、老 OS 兼容性测试、PXE 部署测试），
而不是生产负载。

---

## 4. 底层 BIOS 改造：能做，但不建议

这是“现代化”字面上最激进的方向，也是唯一能真正改变启动行为的方向。事实基础：

- CPU 是 32 位 x86，**不可能**上 UEFI（UEFI 要求 64 位或至少 PEI 64 位支持，
  且 G3 没有 TPM/SPI 布局）；
- coreboot **不支持** ServerWorks GC-LE / CSB5 这一代芯片组
  （coreboot 的 northbridge 只有 amd/Intel/VIA，southbridge 只有 amd/Intel/ricoh/ti）；
- flashrom 只支持 ServerWorks **OSB4**（`enable_flash_osb4`，PCI ID `1166:0200`），
  **不支持** GC-LE/CSB5 的 FWH 编程；也就是说**在板刷写大概率要外挂编程器**。

如果坚持走下去，唯一现实的路径是：

1. 先解决“怎么读写 Flash”：GC-LE + 82802AC 是 FWH 接口，需要
   外挂 CH341A/RT809H + SOP-32 转接座（或者飞线到 FWH 总线）；
2. 用现有 1 MiB 镜像做基线，先只做**无损改动**验证工具链：
   - 换掉 FAT12 虚拟安装盘里的 SmartStart 文件（比如换成自己的 PXE 引导）；
   - 改 POST 字符串/logo（Compaq 的诊断工具是压缩过的，需要单独解）；
   - 替换 Option ROM（网卡 PXE、SCSI BIOS）——这是最安全的实验区，
     因为 G3 的 PCI-X 卡都有自己的 ROM；
3. 只在这些都跑通之后，才考虑动 PEI/内存初始化的汇编——这部分是
   Compaq 私有代码，没有源码，逆向成本以人月计，且一旦刷坏需要拆机重刷。

**更划算的替代方案**：不动 BIOS，用 **iPXE 链式引导** 覆盖启动流程。
把 iPXE 编译成 32 位 Option ROM 烧到网卡上，或者在 iLO 虚拟介质里放
iPXE 的 `.iso`/`.img`，就能实现 PXE/HTTP/iSCSI 启动、脚本化部署，
完全绕过 2004 年的 PXE 实现（它对 UEFI/PXE 2.1 一无所知）。这是
“现代启动体验”与“零 BIOS 风险”之间最好的折中。

---

## 5. 建议的执行顺序

| 阶段 | 内容 | 产出 | 风险 |
|---|---|---|---|
| 0（已完成） | 解包/校验/重建工具链 | `tools/cpqrom.py`、`tools/pkware_dcl.py`、`docs/FINDINGS.md` | 无 |
| 1 | FreeDOS/ISO 离线刷写验证；读回校验 | `tools/mkflash.py`（待写） | 低（可回滚） |
| 2 | iLO 配置即代码 + TLS 终结 + 监控 | `ilo/` 目录 | 低 |
| 3 | Debian 12 i386 最小系统 + 自动化部署 | `os/` 目录 | 中 |
| 4 | iPXE 链式引导 | `boot/ipxe/` | 低 |
| 5（可选） | BIOS 内嵌程序替换（Option ROM/虚拟盘） | `rom/` 实验分支 | 高 |

---

## 附：为什么不做“BIOS 加 TLS 1.2 / 现代加密”

会有人问“能不能给 iLO 加 TLS 1.2”。iLO 1 是独立的 ARM SoC（镜像里能看到
ThreadX V850 引导代码），固件签名且无恢复开关，改一个字节就可能变砖；
而且算力也不够跑现代 TLS。正确做法是**在前面加一层反向代理**（第 2 节），
而不是改固件。

---

## 5. 已落地的工具（本轮完成）

| 工具 | 作用 | 验证 |
|---|---|---|
| `build.sh` | 一键构建中文化 BIOS（自检→裁剪语言→烤字→重打包→预览） | 48 项断言通过 |
| `tools/bios_l10n.py` | 语言表枚举 / 裁剪 / 断言验证 | `verify` 无残留 |
| `tools/fontpatch.py` | 汉字半字形烘焙 + VGA ROM 校验和重算 | 校验和归零 |
| `tools/build_cn.py` | 中英混排改写 + 逐条长度检查 | 18/18 写入成功 |
| `tools/get_unifont.py` | 按需下载 GNU Unifont（不提交） | 缓存 + SHA-256 |
| `tools/mkflash.py` | 生成带 payload 的 DOS 启动盘镜像 | FAT12 卷可读回 |
| `tools/ilo_config.py` | iLO 1.96 配置即代码（CLP + LOCFG XML + 校验脚本） | 生成三份产物 |
| `tools/render_screen.py` | 从构建产物字节渲染屏幕（离线验证） | 见 `docs/img/` |

### 5.1 刷写链路的实际操作顺序

```bash
./build.sh                                  # 得到 build/CPQP2901.92F.cn
python3 tools/get_unifont.py                # 若首次构建
python3 tools/mkflash.py --freedos freedos.img \
    --payload CPQP2901.92F build/CPQP2901.92F.cn \
    --flasher FLASH.BAT --out build/flash.img
# 写入 U 盘（或 iLO 虚拟软驱挂载）
dd if=build/flash.img of=/dev/sdX bs=512 conv=fsync
```

`FLASH.BAT` 需要填入 P29 包实际使用的刷写命令（`cpqsetup.exe` 的
DOS 侧入口或 EROMPAQ 命令行）。`mkflash.py` 只负责介质构造，
不替你猜命令行。

### 5.2 iLO 配置即代码

```bash
python3 tools/ilo_config.py examples/ilo.ini --outdir build/ilo
ssh Administrator@<ilo-ip> < build/ilo/config.clp     # 写入
ssh Administrator@<ilo-ip> < build/ilo/verify.clp     # 读回核对
```

CLP 只覆盖 iLO 1.x 实际支持的字段：`/map1/nic1`（网络，改完自动复位）、
`/map1/config`（`idletimeout`、`oemhp_rcconfig`）、
`/map1/accounts/*`、`/map1/oemhp_vm/*`（虚拟媒体，URL ≤ 80 字符）。

### 5.3 中文化的风险与后续

* 现阶段只能放 **64 个不同汉字**（0x80–0xFF 共 128 码位 ÷ 2），本次用 49 个；
* 菜单条目是代码里直接压栈的立即数（`b8 xx xx` + `e8 call`），
  要汉化菜单得逐处改立即数，属于第二阶段；
* 若需要整套字库，0x224F8 起有 86.8 KB 空洞，但需要先确定 VGA ROM 运行时的
  段地址和字形表指针，风险较高。
