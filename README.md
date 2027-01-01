# DL380

HP ProLiant **DL380 G3** 最后一个官方固件包的逆向分析结果 + 现代化改造工具/方案，
以及一个**可构建的中文化 BIOS 补丁**。

## 仓库内容

| 路径 | 说明 |
|---|---|
| `cp005041.exe` / `cp005041/` | BIOS SoftPaq **CP005041**：System ROM **P29**（2004-09-15），`CPQP2901.92F` |
| `cp023366.exe` / `cp023366/` | iLO SoftPaq **CP023366**：iLO **1.96**（2014-04-30），`ilo196.bin` |
| `cp024810.exe` / `cp024810/` | 网卡 SoftPaq **CP024810**：NC-Series Broadcom 固件升级 v2.1.5.9D（2014-10-09），81 个固件镜像 |
| `build.sh` | 一键构建中文化 BIOS + 自检 + 预览图 |
| `tools/` | 纯 Python 解析/解包/重打包/中文化工具 + 回归测试 |
| `cjk/` | 中文化词表与 `MESSAGES` 对照（可直接改） |
| `docs/CHINESE.md` | **中文化方案**：可行性、机制、容量约束、验证方式 |
| `docs/FINDINGS.md` | 已逆向出的格式、偏移、校验值（全部已验证） |
| `docs/MODERNIZATION.md` | 现代化改造的思路、可行性与执行顺序 |
| `docs/RECOVERY.md` | **无显示机器的刷写方案**：BIOS 自带 ROMPAQ 恢复模式、flash 表解码、自建刷写器 |
| `docs/PXE.md` | **iPXE 替换**：注入点、空闲槽、体积约束、回退方式 |
| `docs/AUDIT.md` | **第三方审查报告**：zip 偏移事故复盘 + 全链路多轮隐患审查（构建→刷机→回退） |
| `docs/HOWTO-ILO.md` | **iLO 完整操作手册**：不用 XP 的管理通道、虚拟介质为什么失败、许可证、端到端流程 |
| `docs/ILO-LICENSE.md` | **iLO 1 许可证**：为什么网上密钥不能用、官方 90 天评估许可怎么申请、装不上怎么办 |
| `docs/NIC-CP024810.md` | **网卡固件 CP024810 全解**：G3 的 BCM5703X（NC7781）只对应 BC 2.43 + IPMI 2.36、没有 PXE 更新，五种镜像格式与刷机风险 |
| `NOTICE.md` | 第三方素材与字体许可（GNU Unifont，含字体例外） |

## 快速开始

```bash
# 中文 BIOS：自检 → 裁剪其他语言 → 烤入汉字 → 重新打包 → 渲染预览
./build.sh

# 只跑自检（不需要字体文件）
./build.sh --check

# 把 BIOS 容器解成 1 MiB 原始镜像（PKWARE DCL 解压，自动校验 CRC）
python3 tools/cpqrom.py cp005041/CPQP2901.92F rom.bin

# 解析 BIOS 内部的 flash 描述符表（解锁序列 / 块几何）
python3 -c "import sys;sys.path.insert(0,'tools');import flashtbl;\
[print(x) for x in flashtbl.plan_flash(open('build/cn.bin','rb').read())]"

# 查看 option ROM 与可用空槽
python3 -c "import sys;sys.path.insert(0,'tools');import optrom;\
print(optrom.find_slots(open('build/stock.bin','rb').read(), 0x8000))"

# iLO 镜像结构概览（只读，不修改）
python3 tools/ilo_image.py cp023366/ilo196.bin

# 生成 iLO 的 CLP / XML 配置脚本
python3 tools/ilo_config.py examples/ilo.ini --outdir build/ilo

# 网卡固件 CP024810：离线校验 / 按 PCI ID 解析 G3 应刷的文件 / 提取计划
python3 tools/nic_fw.py verify
python3 tools/nic_fw.py match   # 默认 DL380 G3 板载 NC7781 (14E4:16A7 / 0E11:00CB)

# iPXE 进 BIOS 打包：Actions 按 pinned commit 构建 14e416a7.rom 后等价于
python3 tools/package_ipxe_bios.py --rom ipxe/src/bin-x86_64-pcbios/14e416a7.rom \
    --ipxe-commit <commit> --outdir build/ipxe-bios-package
# 再封回原厂 SoftPaq exe（同 cpqstub + ZIP 负载，只换 ROMPaq 容器；无签名）
python3 tools/pack_softpaq.py --container build/ipxe-bios-package/CPQP2901.92F.ipxe \
    --out build/ipxe-bios-package/cp005041-ipxe.exe
# 放宽 OS 版：抬掉安装器硬版本门 + XML 补 NT 6.0/6.1 行（XP 客户端可走原厂 exe）
python3 tools/pack_softpaq.py --container build/ipxe-bios-package/CPQP2901.92F.ipxe \
    --out build/ipxe-bios-package/cp005041-ipxe-relax.exe --relax-os

# 许可证：校验形状（离线）/ 查设备状态 / 生成安装脚本
python3 tools/ilo_license.py check 247RH-ZPJ8S-7B17D-FCE55-DDD17
python3 tools/ilo_license.py detect --host <ilo-ip>
python3 tools/ilo_license.py install --key <KEY> --host <ilo-ip> --outdir build/ilo

# iLO 虚拟介质的 HTTP 服务器（支持 Range —— python -m http.server 不支持）
python3 -u tools/vmserver.py build/ --port 8000

# 生成带固件负载的 DOS 启动盘镜像
python3 tools/mkflash.py --freedos freedos.img \
    --payload CPQP2901.92F build/CPQP2901.92F.cn \
    --flasher FLASH.BAT --out build/flash.img

# 回归测试
python3 -m unittest discover -s tools -v
python3 tools/selftest.py
```

`tools/cpqrom.py` 的输出镜像 SHA-256 为
`88189508809a57c9fbc50afe13c7646f55fd6ea7298cbe0510df2737cec73314`。

![中文 POST 预览](docs/img/chinese-post-preview.png)

## 七个核心结论

1. **BIOS 不是加密的**，是 PKWARE Data Compression Library 压缩的 16 × 64 KB
   容器（证据：`cqsfbase.dll` 里的 PKWARE 版权字符串）。已完整解出并可
   **逐字节无损重建**，修改后也能重新打包通过 CRC。
2. **中文化可行，而且是纯数据补丁**。POST 全部走 INT 10h AH=0Eh，字形来自
   ATI VGA ROM 内 `0x8C6F2` 的 256×8×16 字符发生器。删掉 FR/IT/DE/ES 后，
   码位 0x80–0xFF 成为死数据，回收成 **64 个"双格拼接"的 16×16 汉字**，
   不改一行动画代码。详见 `docs/CHINESE.md`。
3. **iLO 1.96 是签名镜像**，引导块有 “Image validated” 逻辑，且 iLO 1 没有
   恢复开关——只做自动化刷写，不做二进制修改。但**配置**完全可脚本化
   （CLP/XML），见 `tools/ilo_config.py`。
4. 这台机器是**纯 32 位**平台：Debian 12 i386 是现实上限。
5. **官方更新程序只是壳，刷写逻辑在 BIOS 里**。`cpqftbl.sys` 只做一件事：
   在传统 1 MB 窗口里扫 `$CPQFLSH` 签名，找到 BIOS 自带的 flash 描述符表，
   再按表里的 PCI 写去解锁 FWH。已完整解出：控制器 `0E11:B203`、
   解锁寄存器 `config[0x28]`、解锁值 `D0` → `DC`。
   **所以可以不依赖官方程序刷写**，见 `docs/RECOVERY.md`。
6. **PXE 可以换成 iPXE，只需改两条立即数**。原 PXE 在 flash `0x7A000`，
   BIOS 用 `0xDCBE9` 处的 `rep movsd` 把它拷进 ROM 窗口，源地址和长度都是
   硬编码立即数。空闲槽 `0x224F8`（86 KB）零重叠，回退是免费的。
   详见 `docs/PXE.md`。
7. **网卡 NVRAM 里没有 PXE，G3 的 PXE 在 BIOS 里**。CP024810 全解后确认：
   板载 NC7781（BCM5703X，`14E4:16A7/0E11:00CB`）在该包里只有 Boot Code 2.43
   和 ASF/IPMI 2.36 两个文件，没有 PXE 镜像。网卡侧固件默认不刷（Linux `tg3`
   驱动不需要它），PXE 现代化走结论 6 的 BIOS 路线。详见 `docs/NIC-CP024810.md`。

## 中文化实现一览

| 环节 | 做法 | 产物 |
|---|---|---|
| 删除其他语言 | 4 张语言表的非英语记录**重定向到英文块**（只改 20 字节，字符串区零改动） | `tools/bios_l10n.py` |
| 汉字入字库 | 每个汉字拆成左/右两个 8×16 半字形，占用相邻的两个码位 | `tools/fontpatch.py` |
| 字符串改写 | 中英混排，逐条比对原始长度，装不下就跳过并报明 | `tools/build_cn.py` |
| 字形来源 | GNU Unifont 15.0.06 16px 点阵，按需下载、不提交 | `tools/get_unifont.py` |
| 验证 | 48 项断言 + 从产物字节直接渲染屏幕 | `tools/selftest.py`、`tools/render_screen.py` |
| 刷写介质 | 1.44 MB 启动盘：payload + AUTOEXEC + SHA256 | `tools/mkflash.py` |
| 刷写可行性 | 解析 BIOS 自带 flash 表，校验镜像可否安全刷入 | `tools/flashtbl.py` |
| PXE 替换 | 校验/放置 option ROM，重定向影子拷贝 | `tools/optrom.py` |
| PXE 打包 | Actions 构建 iPXE `.rom`、生成可回滚 BIOS 包并封回原厂 SoftPaq exe（先链式预检） | `tools/package_ipxe_bios.py`、`tools/pack_softpaq.py`、`.github/workflows/build-ipxe-bios.yml` |

**能力边界**：字库只有 0x80–0xFF 共 128 个码位，因此单次构建最多 64 个汉字；
本次实际用了 49 个，覆盖内存自检、CPU 信息、错误提示等核心屏。要支持完整
菜单，需要第二套字库页或改代码中的字符串立即数，见 `docs/CHINESE.md` 第 9 节。
