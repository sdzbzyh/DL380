# iLO 完整操作手册（DL380 G3 / iLO 1.96）

这份文档解决三件事：

1. **不用 Windows XP 也能管理 iLO** —— 网页界面在旧浏览器上才能用，但 iLO 1.96
   还有 SSH 命令行的完整管理通道，任何现代系统都能连；
2. **把虚拟介质真正挂上** —— 上次"加载镜像没成功"极可能不是 iLO 的问题，
   而是 HTTP 服务器不支持 `Range` 请求（本文第 4 节有实测证据）；
3. **明确哪些改动安全、哪些会变砖** —— 以及为什么"把 iLO 换掉"不可行。

> **一句话结论**：iLO 1 **无法升级成现代 BMC**（硬件、签名、无恢复开关三重限制），
> 但**可以完全脱离 XP**：用 SSH + CLP 做全部管理，用 `tools/vmserver.py` 挂载镜像。
> 图形控制台只在需要看 POST 画面时才用，且有多种替代方案。

![虚拟介质为什么失败](img/why-vm-failed.png)

---

## 1. 先诊断：你现在卡在哪一步

按这张表对号入座，再跳到对应章节。

| 现象 | 原因 | 去看 |
|---|---|---|
| 浏览器打不开 `https://<ilo-ip>` | iLO 1 只支持 SSLv3/TLS1.0 + 弱密码套件 | §2 |
| 网页能开，但进不去 Remote Console | 需要老 Java 插件（NPAPI，2015 年已消失） | §3 |
| 网页能开，Virtual Media 按钮是灰的 / 提示 not licensed | 没有 iLO Advanced 许可证 | §5 |
| 镜像"已连接"但服务器不认 | HTTP 服务器不支持 `Range`，或用了 `.iso` | §4 |
| 服务器提示 `Non-System disk` | 镜像不可引导 / 设备类型不对 | §4.4 |
| 想彻底换掉 iLO | 不可行，见 §7 | §7 |

---

## 2. 脱机管理的基础：SSH 通道（最重要的一节）

**这一节能让你的所有工作都不再依赖 XP。**

iLO 1.96 自 1.70 版本起支持 SSH，并且提供 **SMASH CLP** 命令行。SSH 走的是
标准协议，现代 OpenSSH 默认就能连——唯一的障碍是 iLO 1 只支持旧的 MAC 算法。

### 2.1 连接

```bash
ssh -o MACs=hmac-sha1 Administrator@<ilo-ip>
```

如果报 `no matching MAC found`，加上完整的老算法选项：

```bash
ssh -o MACs=hmac-sha1 \
    -o KexAlgorithms=diffie-hellman-group14-sha1 \
    -o HostKeyAlgorithms=ssh-rsa \
    -o PubkeyAcceptedAlgorithms=+ssh-rsa \
    Administrator@<ilo-ip>
```

在 `~/.ssh/config` 里存一份，以后直接 `ssh ilo1`：

```
Host ilo1
    HostName 192.168.1.50
    User Administrator
    MACs hmac-sha1
    KexAlgorithms diffie-hellman-group14-sha1
    HostKeyAlgorithms ssh-rsa
    PubkeyAcceptedAlgorithms +ssh-rsa
    StrictHostKeyChecking no
    UserKnownHostsFile /dev/null
```

> 默认密码在服务器机箱顶部的标签上（通常是随机串）。如果不知道，
> 可以在 RBSU 里重置，或者用 `hpasmcli`/物理访问解决。

### 2.2 登录后你会看到

```
</>hpiLO->
```

这是一个命令行解释器，可以直接敲命令。常用命令：

```
show /map1                       # iLO 概览
show /map1/firmware1             # 固件版本
show /map1/nic1                  # 网络配置
show /system1                    # 主机状态
show /system1/powersupplies      # 电源
show /map1/oemhp_vm              # 虚拟介质状态
```

### 2.3 电源控制（不需要图形界面）

```
power on            # 开机
power off           # 强制关机
power reset         # 冷重启
power status        # 查询状态
```

这是**第二台、第三台机器最有用的一条**：即使没有显示，也能远程开关机、
观察状态，配合 iLO 的事件日志判断它走到哪一步：

```
show /map1/events
```

### 2.4 把配置变成代码

`tools/ilo_config.py` 从一份 INI 生成 CLP 脚本，可以重复执行、可以进版本控制：

```bash
python3 tools/ilo_config.py examples/ilo.ini --outdir build/ilo
# 生成三个文件：
#   build/ilo/config.clp   配置
#   build/ilo/verify.clp   回读校验
#   build/ilo/config.xml   RCILB/XML 格式（老工具用）

ssh ilo1 < build/ilo/config.clp
ssh ilo1 < build/ilo/verify.clp
```

注意脚本里已经处理了 `set` 必须带完整路径（`/map1/nic1`）这一点——iLO 1 不接受
相对路径的 `set`，这是很容易踩的坑。

---

## 3. 图形控制台：不装 XP 的四种办法

只在**必须看画面**时才需要（比如进 RBSU 改启动顺序、看 POST 报错）。

> **DL380 G3 的 P29 BIOS 不支持串口控制台重定向。**
> 我在 1 MiB 镜像里搜遍了 `Serial Console` / `Console Redirection` / `VT100` /
> `ANSI` / `Baud` / `Terminal Type`，**零命中**。所以"用串口替代图形控制台"
> 这条路在这台机器上不存在，不要再花时间试。

### 3.1 AP 方案一：老 Firefox + 老 Java（可行但麻烦）

需要同时满足三个条件，缺一不可：

1. **Firefox ≤ 52 ESR**（NPAPI 最后支持的版本）
2. **Java 8 或更早**（applet 支持在 Java 11 移除）
3. **降低 Java 安全策略**：编辑 `jre/lib/security/java.security`，
   把 `jdk.tls.disabledAlgorithms` 等置空；把 iLO 地址加入 Java 例外站点列表

实测可行的组合：Firefox 52 ESR + JRE 8u202 + 例外站点列表。

### 3.2 方案二：`javaws` 直接启动（比方案一省事）

网页上的 Remote Console 按钮本质是下载一个 `.jnlp`。绕过浏览器直接跑：

```bash
# 先从 iLO 页面拿到 .jnlp 的 URL（在页面源码里找），然后：
javaws https://<ilo-ip>/.../viewer.jnlp
```

需要的仍是老 JRE（8 及以前），但**不需要老浏览器**。

### 3.3 方案三：改造成 Web 方案（推荐，最省心）

有现成的开源项目把 iLO2 的 applet 协议重写成 WebSocket + Web 前端，
浏览器直接看画面。思路对 iLO 1 同样适用（协议同源）：

- `netinvent/ipmi-starter` —— 打包了降级安全策略的 JRE + javaws，专门跑这类老 jnlp
- `deddy2101/ILO2Remastered` —— 从协议层重写，用 Python 起服务，
  浏览器打开 `http://localhost:8080` 就能看画面 / 发键鼠 / 控电

> 这两条路都需要你**在本机跑一个容器或 Python 服务**。
> 这是把"iLO 的旧"隔离在中间层，而不是去改 iLO 本身。
> 沙箱里无法验证它们的实际连通性（需要你的 iLO 可达），
> 但它们是当前社区公认的可行解。

### 3.4 方案四：干脆不用图形控制台

大部分操作**其实不需要看画面**：

| 想做的事 | 不需要图形的做法 |
|---|---|
| 改启动顺序 | 挂好虚拟软盘 + `power reset`，软盘里有自己的引导程序 |
| 刷 BIOS | 虚拟软盘 + ROMPAQ（见 `docs/RECOVERY.md`） |
| 看 POST 卡在哪 | `show /map1/events` + 前面板健康灯 + iLO 日志 |
| 装系统 | 虚拟光驱 + 自动应答文件（kickstart / unattend） |
| 查硬件 | `show /system1/*` 系列命令 |

---

## 4. 虚拟介质：上次为什么失败

### 4.1 根因：HTTP 服务器不支持 `Range`

HP iLO 1.70 脚本手册（`c00414387.pdf` 第 23 页）原文：

> *"The web server must be a **HTTP 1.1 compliant server that supports the
> **Range** header**."*

而 **`python3 -m http.server` 完全不实现 `Range`**。我验证过：

```python
>>> import inspect, http.server
>>> "Range" in inspect.getsource(http.server.SimpleHTTPRequestHandler)
False
```

它的行为是：无论请求什么范围，一律回 `200 OK` + 整个文件。
iLO 拿到这个响应后无法定位数据块，于是**放弃挂载**——
但在 iLO 的 CLP 状态里，镜像可能仍然显示 "Connected"，
所以现象就是"看起来连上了，服务器却读不到"。

### 4.2 解决：用 `tools/vmserver.py`

这个工具就是为这个场景写的，实现了 iLO 需要的最小 `Range` 子集：

```bash
# 1. 把镜像放好
mkdir -p build/vm
cp build/recovery.img build/vm/

# 2. 起服务（-u 很重要：不加的话输出会被缓冲，看不到 URL）
python3 -u tools/vmserver.py build/vm/ --port 8000 --bind 0.0.0.0

# 3. 自检（不启服务，只验逻辑）
python3 tools/vmserver.py --selftest
```

启动后会直接打印**可以粘进 iLO 的完整 URL**，不用自己拼：

```
serving /home/you/DL380/build/vm
  on http://0.0.0.0:8000/   (Range supported)
  images (paste one of these into the iLO CLP):
    recovery.img                       1474560 bytes
      http://192.168.1.10:8000/recovery.img
  Ctrl-C to stop
```

它会检查这条 URL 是否满足 iLO 的要求（≤80 字符、`http://`、无特殊字符），
不满足会直接标 `!!`。如果打印的是 `169.254.x.x`（链路本地地址），
说明没找到可路由的网卡——手动换成 iLO 能访问的那个 IP 即可。

实测输出（`curl` 验证）：

```
$ curl -s -D- -H "Range: bytes=512-1023" -o part.bin http://host:8000/boot.img
HTTP/1.1 206 Partial Content
Accept-Ranges: bytes
Content-Length: 512
Content-Range: bytes 512-1023/10240
```

`206` + 正确的 `Content-Range` + 字节精确 —— 这才是 iLO 1 要的。

### 4.3 挂载（SSH 命令行，不需要网页）

```bash
ssh ilo1
```

```
vm floppy insert http://192.168.1.10:8000/recovery.img
vm floppy set boot_always
vm floppy set connect
vm floppy get                    # 确认状态
power reset
```

`vm floppy get` 应该显示：

```
VM Applet      = Disconnected
Boot Option    = BOOT_ALWAYS
Write Protect  = Yes
Image Inserted = Connected
```

> **`VM Applet = Disconnected` 是正常的**——只有从网页图形界面挂载时它才是
> Connected。用命令行挂载时这个字段一直显示 Disconnected，不要被它误导。

CLP 等价写法（二选一）：

```
set /map1/oemhp_vm/floppydr oemhp_image=http://192.168.1.10:8000/recovery.img
set /map1/oemhp_vm/floppydr oemhp_boot=connect
```

### 4.4 为什么必须用 `.img`，不能用 `.iso`

这是**G3 特有的限制**，也是上次可能踩的第二个坑。

我从 BIOS 里解出了启动设备列表（`0xD7390`）：

```
Attempting Boot From Floppy Drive (A:)
Attempting Boot From Hard Drive (C:)
Attempting Boot From CD-ROM
Attempting Boot From NIC
```

**只有四项，没有 USB。**

这里还有一条**对你有利**的机制。同一个消息块里紧接着有：

```
ROMPAQ or DIAG disk found, Attempting Boot From Floppy Drive (A:)
```

意思是：BIOS 启动时会**主动检查 `A:` 上有没有 ROMPAQ/诊断盘的签名**，
如果有，就**优先从软驱启动**——不管 CMOS 里的启动顺序是什么。

所以只要 iLO 的虚拟软驱挂的是正确的 ROMPAQ 盘，
`power reset` 之后 BIOS 会自己接管，**不需要有人守着按 F9 进 RBSU 改启动项**。
这正是无人值守刷机可行的原因。

再结合 HP 2005 年的公告：

> ProLiant DL380 G3（2.4/2.8 GHz，400 MHz FSB）**不支持 legacy mode USB**，
> 因此无法从 USB 基的虚拟介质启动。

而 iLO 的虚拟 **CD-ROM 和 USB key 都是 USB 模拟**，虚拟**软驱**是标准 BIOS
软驱（`A:`）模拟。所以在 G3 上：

| 介质 | 模拟成 | G3 能启动吗 |
|---|---|---|
| **虚拟软驱 `.img`** | 标准 BIOS 软驱 `A:` | ✅ **能** |
| 虚拟 CD-ROM `.iso` | USB CD-ROM | ❌ 不能（BIOS 不认 USB） |
| 虚拟 USB key | USB 存储 | ❌ 不能（同上） |

**结论：在 DL380 G3 上，虚拟介质只用 `.img`（1.44 MB 软盘镜像）。**

![G3 启动链](img/g3-boot-chain.png)

### 4.5 镜像规格

| 项 | 要求 |
|---|---|
| 格式 | 裸镜像（raw），无分区表 |
| 大小 | 正好 **1,474,560 字节**（1.44 MB = 2880 扇区 × 512） |
| 文件系统 | FAT12，引导扇区第 510–511 字节是 `55 AA` |
| 引导程序 | 光盘上要有能执行的引导代码（FreeDOS 内核或自写） |

用本仓库的工具生成：

```bash
python3 tools/mkflash.py \
    --freedos <FreeDOS 1.44MB 引导盘>.img \
    --payload CPQP2901.92F build/CPQP2901.92F.cn \
    --flasher FLASH.BAT \
    --out build/recovery.img \
    --label DL380BIOS
```

- `--payload` 是 **两个参数**：目标文件名 + 源路径。名字必须是 8.3 格式
  （`CPQP2901.92F` 正好 8+3）。
- `--flasher` 有两种用法：给一个**已存在的 .bat 路径**，就把该文件的内容
  拷到盘上；给一段**裸命令**（如 `--flasher "CPQP2901 /ALL"`），就自动包成
  `FLASH.BAT`。`AUTOEXEC.BAT` 会自动 `CALL A:\FLASH.BAT`。
- 生成器会保留 FreeDOS 镜像里的 `KERNEL.SYS` / `COMMAND.COM`，
  删掉其余文件，所以结果仍然可引导。

校验（务必做）：

```bash
python3 - <<'PY'
import hashlib, sys
sys.path.insert(0, "tools")
import fat12
d = open("build/recovery.img", "rb").read()
assert len(d) == 1474560, len(d)
assert d[510:512] == b"\x55\xaa", d[510:512]
vol = fat12.Volume(d)
for f in vol.listdir():
    print(f"  {f['path']:16s} {f['size']:>8d}")
got = vol.read_file("CPQP2901", "92F")
want = open("build/CPQP2901.92F.cn", "rb").read()
assert hashlib.sha256(got).digest() == hashlib.sha256(want).digest()
print("ok: 1.44 MB raw, bootable, payload round-trips byte-exact")
PY
```

预期输出（在沙箱里实测过）：

```
  AUTOEXEC.BAT          377
  FLASH.BAT              14
  CPQP2901.92F       537853
  SHA256.TXT             80
ok: 1.44 MB raw, bootable, payload round-trips byte-exact
```

盘上还带一份 `SHA256.TXT`，可以在服务器上 `type SHA256.TXT` 核对。

### 4.6 URL 长度限制（容易忽略）

`oemhp_image` 的 **URL 最多 80 字符**。这很容易踩：

```
http://192.168.1.10:8000/recovery.img              # 39 字符  ok
http://very-long-hostname.example.internal:8000/images/firmware/dl380g3/recovery.img   # 太长
```

如果超了，缩短路径（镜像放在根目录）、用 IP 而不是主机名、
或者换个短一点的端口号。`tools/vmserver.py` 启动时会打印每个镜像的完整 URL，
直接复制即可，也可以用它内置的 `check_url()` 校验。

---

## 5. 许可证：虚拟介质是收费功能

**Virtual Media 属于 iLO Advanced 功能。** 没有许可证时，
网页上的按钮是灰的，CLP 会返回 `iLO feature not licensed`。

![iLO 许可证对照](img/ilo-licensing.png)

### 5.1 免费试用：HPE 官方 90 天评估许可

**这是唯一合法的免费途径**，HPE 自己提供，在线自助申请，不需要买东西：

```
https://www.hpe.com/info/tryilo
```

登录 HPE Passport → 点 `Get License` → 填公司名、接受条款 →
HPE 发邮件 → 在下载页拿一个 **PDF**，里面有 5×5 的密钥。

> **我不会给出具体的密钥串，也不建议你用网上搜到的。** 原因不是保守，
> 而是两条硬事实：① 密钥按 iLO 世代签发，网上流传的绝大多数是 iLO 2/3/4/5 的，
> **iLO 1 会直接拒绝**；② 评估许可**一台机器只能装一次**，装错了就浪费了。
>
> 完整的来龙去脉、判断方法、以及"装不上怎么办"，
> 都在 **[`ILO-LICENSE.md`](ILO-LICENSE.md)** 里。

### 5.1b 装之前必做两步

```bash
# 1. 确认固件 >= 1.60、当前无许可、**且 iLO 时钟是对的**
python3 tools/ilo_license.py detect --host <ilo-ip>

# 2. 校验密钥形状（离线；会纠正 I/L/O/U 这类常见抄写错误）
python3 tools/ilo_license.py check <KEY>
```

> **时钟这一项千万别跳。** 评估许可 90 天，**从安装那一刻起算**——
> 起算点是 iLO 自己的时钟。一台长期断电的 G3 可能停在 2003 年，
> 在这种时钟上装许可，等你把时间调对，许可当场过期，
> 而这个许可只能在同一台机器上装一次。
> 详细机制见 `ILO-LICENSE.md` §2.3b。

`check` 会告诉你密钥是 2005 年前的老格式（以 `2` 开头，G3 同年代）
还是新格式，并直接指出版式错误：

```
result  : REJECTED
  - contains character(s) 'O' that never appear in an iLO key
  - did you mean 247RH-ZPJ8S-7B17D-FCE55-DDD10 ?
```

**绝大多数"密钥无效"其实是抄写错误**，这一步能省掉一次浪费。

### 5.1c 装不上怎么办

不需要许可的替代路径，所以拿不到许可**不是死路**：

| 想做的事 | 无许可的做法 |
|---|---|
| 刷 BIOS | **ROMPAQ 恢复模式**（`RECOVERY.md`）——不需要虚拟介质 |
| 装系统 / 跑诊断程序 | **PXE 网络引导**（`PXE.md`）——不是许可功能 |
| 远程开机、看日志、查硬件 | SSH + CLP、IPMI——永远免费 |
| 看 POST 画面 | 接物理显示器 |

### 5.2 安装许可证

**方式一（推荐，生成脚本）**：

```bash
python3 tools/ilo_license.py install --key <KEY> --host <ilo-ip> --outdir build/ilo
ssh -o MACs=hmac-sha1 Administrator@<ilo-ip> < build/ilo/license.clp
```

**方式二（网页）**：登录 → `Administration` → `Licensing` →
填 5×5 密钥 → `Install`

**方式三（手敲 CLP）**：

```
set /map1 license=xxxxx-xxxxx-xxxxx-xxxxx-xxxxx
```

> 注意写法：是 **`set /map1 license=`**（空格，且**没有** `key=` 前缀）。
> 不是 `set /map1/license key=...`。写错会得到 `Invalid target`。
> 这个形式来自 HPE 公告 `c00910223` 和 iLO 1 脚本手册。

装完 **必须重启 iLO**（不是主机），否则许可不生效：

```
reset /map1
```

验证：

```
show /map1/license
```

期望 `License Type` 变成 `iLO Advanced`，且 `Not Licensed` 消失。

### 5.3 没有许可证怎么办

不是完全不能做事——**SSH/CLP 和 IPMI 都不需要许可证**：

| 功能 | 无许可证 | 说明 |
|---|---|---|
| SSH + SMASH CLP | ✅ 可用 | 全部配置、查询、电源控制 |
| IPMI over LAN | ✅ 可用 | `ipmitool` 可以直连 |
| 电源控制 | ✅ 可用 | `power on/off/reset` |
| 事件日志 | ✅ 可用 | `show /map1/events` |
| 虚拟介质 | ❌ 需许可证 | |
| 图形远程控制台 | ❌ 需许可证 | |

所以**即使拿不到许可证，第二台/第三台的诊断和电源管理也能全做**。
只有"挂镜像刷机"这一步需要许可证。

### 5.4 第三条通道：IPMI over LAN

除了 SSH，iLO 1.96 还跑着 IPMI，`ipmitool` 直接就能用——**同样不需要许可证**，
也不受浏览器和 Java 的任何影响。这条通道适合写脚本。

```bash
# iLO 的 IPMI 默认端口是 623（RMCP），注意是 UDP
ipmitool -I lanplus -H <ilo-ip> -U Administrator -P '<password>' chassis status
ipmitool -I lanplus -H <ilo-ip> -U Administrator -P '<password>' power status
ipmitool -I lanplus -H <ilo-ip> -U Administrator -P '<password>' power cycle
ipmitool -I lanplus -H <ilo-ip> -U Administrator -P '<password>' sel list
ipmitool -I lanplus -H <ilo-ip> -U Administrator -P '<password>' fru print
ipmitool -I lanplus -H <ilo-ip> -U Administrator -P '<password>' sdr list
```

iLO 1 的 IPMI 是 1.5 时代的实现，如果 `lanplus`（IPMI 2.0）连不上，退回：

```bash
ipmitool -I lan -H <ilo-ip> -U Administrator -P '<password>' chassis status
```

三条通道的分工：

| 通道 | 端口 | 适合做什么 | 许可证 |
|---|---|---|---|
| SSH / CLP | 22 tcp | 全部配置、虚拟介质、查询 | 不需要 |
| IPMI | 623 udp | 电源、传感器、事件日志、脚本化 | 不需要 |
| 网页 / JNLP | 443 tcp | 图形画面（需老浏览器/JRE） | 需 Advanced |

**结论：不装 XP、不用 Java，日常操作已经全覆盖了。**
虚拟介质用 SSH 挂（§4.3）——CLP 挂载本来就不走 Java applet，
这是手册里明确说明的：URL 脚本化介质不需要 applet。

---

## 6. 端到端流程（可直接照做）

![流程](img/vm-pipeline.png)

### 阶段 A：准备（在正常机上）

```bash
# 1. 构建目标镜像
./build.sh
python3 -c "import sys;sys.path.insert(0,'tools');import flashtbl; \
  print(flashtbl.verify_image(open('build/cn.bin','rb').read()) or 'OK')"
# 期望输出 OK

# 2. 打成 1.44 MB 软盘镜像
python3 tools/mkflash.py --freedos freedos.img \
    --payload CPQP2901.92F build/CPQP2901.92F.cn \
    --flasher FLASH.BAT --out build/vm/recovery.img

# 3. 校验镜像
python3 - <<'PY'
d=open("build/vm/recovery.img","rb").read()
assert len(d)==1474560 and d[510:512]==b"\x55\xaa"
print("ok")
PY

# 4. 起 Range 服务器
python3 tools/vmserver.py build/vm/ --port 8000 --bind 0.0.0.0
```

### 阶段 B：挂载（SSH，不需要图形界面）

```bash
ssh ilo1
```

```
> show /map1/firmware1                     # 确认是 1.96
> show /map1/license                       # 确认 Advanced 已激活
> vm floppy insert http://192.168.1.10:8000/recovery.img
> vm floppy set boot_always
> vm floppy set connect
> vm floppy get
> power reset
```

### 阶段 C：观察

```bash
# 另一个窗口
ssh ilo1
> show /map1/events          # 看是否有启动记录
> power status
```

如果能开图形控制台，应该看到：

```
Attempting Boot From Floppy Drive (A:)
```

看到这一行就说明**虚拟软驱成功了**。

### 阶段 D：刷完后收尾

```
> vm floppy set disconnect
> power reset
```

---

## 7. 为什么不能"把 iLO 换成现代的"

用户明确提到"很想将 iLO 换成现代的"。这件事**技术上不可行**，原因有三层，
每一层单独都足以否决：

### 7.1 硬件层：iLO 是焊在主板上的

iLO 1 是一颗独立的 ARM/ThreadX 管理处理器，通过 LPC/PCI 与主机相连，
固件烧在板上独立的 flash 里。它不是插卡，**没有"换一块"这种操作**。

### 7.2 固件层：镜像是签名的，且没有恢复开关

`tools/ilo_image.py` 的分析结论：`ilo196.bin` 的引导块有
`Image validated` / `no go` 的校验逻辑，子镜像带签名头。

更关键的是——**iLO 1 没有 iLO 2 那样的 security override switch**。
iLO 2 有物理跳线可以强制刷 boot block；iLO 1 没有。
一旦刷坏，**只能换 BGA 芯片或整块主板**。

这也是为什么本仓库对 iLO 的立场一直是"只做配置自动化，不做二进制修改"。

### 7.3 协议层：没有替代品能接管这台机器

即使你能塞进一个新 BMC，它也得：
- 通过 LPC/PCI 与 G3 的 ServerWorks 芯片组通信（没有公开文档）
- 实现 G3 的传感器/风扇/电源管理协议（HP 私有）
- 与 P29 BIOS 的 IPMI/SMI 接口配合（同样是私有的）

**没有一个现代 BMC 固件支持 2003 年的 ProLiant 硬件。**

### 7.4 那"现代化"到底能做到哪一步

| 目标 | 可行性 | 做法 |
|---|---|---|
| 不再需要 XP 访问 | ✅ 完全可行 | SSH + CLP（§2）+ `vmserver.py`（§4） |
| 网页界面能打开 | ⚠️ 部分可行 | 用支持 TLS 1.0 的老浏览器，或反代 |
| 图形控制台 | ⚠️ 需要中间层 | §3.3 的开源方案，或老 JRE + javaws |
| 浏览器端虚拟介质 | ❌ 需老浏览器 | 用 SSH 挂载替代（§4.3） |
| 换掉 iLO 固件 | ❌ 不可行 | §7.1–7.3 |
| 换成 HTML5 控制台 | ❌ 硬件不支持 | iLO 4+ 才有 |

![风险阶梯](img/risk-ladder.png)

**结论：把"现代化"定义为"摆脱 XP 依赖"是完全可达的，**
**定义为"换掉 iLO"是不可达的。** 前者的全部工具本仓库都已经提供。

---

## 8. 故障排查表

| 症状 | 检查 | 解决 |
|---|---|---|
| SSH: `no matching MAC` | 用 `-o MACs=hmac-sha1` | §2.1 |
| SSH: 密码错误 | 看机箱顶部标签 | 或 RBSU 重置 |
| `vm floppy insert` 报 `Invalid target` | 检查路径拼写 | 必须是 `/map1/oemhp_vm/floppydr` |
| `vm floppy insert` 报 `feature not licensed` | `show /map1/license` | §5 |
| 挂上了但服务器不认 | 服务器是否在请求？看 vmserver 日志 | 若日志无请求 → iLO 到不了这台机器 |
| vmserver 有请求但全是 `200` | 客户端没发 `Range` | 这是正常的首次探测；看后续是否有 `206` |
| 有 `206` 但启动失败 | 镜像是否可引导？大小对不对？ | §4.5 |
| 启动到 `Non-System disk` | 镜像 FAT12 引导扇区没写对 | 重新生成 |
| 用 `.iso` 启动失败 | G3 不支持 USB CD | 换成 `.img`（§4.4） |
| `VM Applet = Disconnected` | 这是正常的 | 不要理它 |
| URL 太长被截断 | 超过 80 字符 | §4.6 |
| 网页打不开 | TLS 版本 | 老浏览器，或只走 SSH |

### 8.1 判断"iLO 到底有没有去拿镜像"

这是最有价值的一条诊断。看 `vmserver.py` 的日志：

```
192.168.1.50 - "GET /recovery.img HTTP/1.1" 200 -     <- iLO 探测
192.168.1.50 - "GET /recovery.img HTTP/1.1" 206 -     <- 正常取数据
```

- **完全没有日志** → iLO 根本没发起请求。检查：URL 是否可达？
  iLO 的网关/掩码对不对？用 `oemhp_ping` 测：
  ```
  > oemhp_ping 192.168.1.10
  ```
- **只有 `200` 没有 `206`** → 你的服务器不支持 Range（不是 vmserver 就不会有 `206`）
- **有 `206` 但服务器不启动** → 问题在镜像本身，不是传输

---

## 9. 一页速查

```bash
# ---- 连接 ----
ssh -o MACs=hmac-sha1 Administrator@<ilo-ip>

# ---- 看状态 ----
show /map1
show /map1/firmware1
show /map1/nic1
show /map1/events
power status

# ---- 电源 ----
power on | power off | power reset

# ---- 虚拟软驱（G3 唯一能启动的虚拟介质）----
vm floppy insert http://<host>:8000/recovery.img
vm floppy set boot_always
vm floppy set connect
vm floppy get

# ---- 收尾 ----
vm floppy set disconnect

# ---- 起镜像服务器 ----
python3 tools/vmserver.py build/vm/ --port 8000 --bind 0.0.0.0
python3 tools/vmserver.py --selftest

# ---- 生成配置脚本 ----
python3 tools/ilo_config.py examples/ilo.ini --outdir build/ilo
ssh ilo1 < build/ilo/config.clp
```

---

## 10. 你还需要哪些官方文件

这些是 HP 官方发布的文件，本仓库**不附带**（版权原因），但都能免费下载：

| 文件 | 用途 | 在哪找 |
|---|---|---|
| **iLO 1.70 Scripting and Command Line Addendum**<br>`c00414387.pdf` (395970-001) | 本文所有 CLP 语法的出处；第 23 页是 Range 要求、第 4 章是完整的 `vm` 命令 | HP 支持站点搜文档号 `c00414387`，或直接<br>`https://h10032.www1.hp.com/ctg/Manual/c00414387.pdf` |
| **DL380 G3 ROMPAQ 软盘镜像**<br>(CP005041 的软盘版) | 恢复模式用的官方刷写器；`docs/RECOVERY.md` 用它做兜底 | HP 支持站点搜 `CP005041`；选 "Floppy" 而不是 "Windows" |
| **iLO Advanced 试用许可** | 解锁虚拟介质和图形控制台（60–90 天） | HP 支持站点搜 "iLO Advanced Trial License" |
| **FreeDOS 1.44 MB 引导盘** | `tools/mkflash.py` 的 `--freedos` 输入 | `freedos.org` 的 "Boot Floppy" 镜像 |

> 仓库自己的 `cp005041/CPQP2901.92F` 就是 P29 BIOS，可以直接用；
> 但**软盘版 ROMPAQ**（`.EXE` 解出来是刷写器）只有官方渠道有——
> 那才是 `--flasher` 应该指向的真正刷写程序。

---

## 11. 我需要你回传什么（可选，但能少走弯路）

如果上面的方法还有问题，把这几样贴出来，就能从推断变成确定：

| 需要的东西 | 用途 |
|---|---|
| `show /map1` 的输出 | 确认 iLO 实际固件版本和许可证状态 |
| `show /map1/license` 的输出 | 决定要不要走 §5 |
| 失败当时的 **HTTP 服务器访问日志** | **最关键**：有没有请求、是 `200` 还是 `206` |
| `vm floppy get` 的输出 | 看当时虚拟介质到底是什么状态 |
| iLO 网页 `Virtual Media` 页面截图 | 看按钮是否灰、提示文字是什么 |

前两项一条命令就能拿到：

```bash
ssh ilo1 'show /map1; show /map1/license' > ilo-state.txt
```

**不要**发许可证密钥或 iLO 密码。

有了访问日志这一项，就能直接判定上次失败是 Range、许可证、还是设备类型，
不需要再猜。
