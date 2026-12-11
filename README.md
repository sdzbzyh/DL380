# DL380

HP ProLiant **DL380 G3** 最后一个官方固件包的逆向分析结果 + 现代化改造工具/方案。

## 仓库内容

| 路径 | 说明 |
|---|---|
| `cp005041.exe` / `cp005041/` | BIOS SoftPaq **CP005041**：System ROM **P29**（2004-09-15），`CPQP2901.92F` |
| `cp023366.exe` / `cp023366/` | iLO SoftPaq **CP023366**：iLO **1.96**（2014-04-30），`ilo196.bin` |
| `tools/` | 纯 Python 解析/解包/重打包工具 + 回归测试 |
| `docs/FINDINGS.md` | 已逆向出的格式、偏移、校验值（全部已验证） |
| `docs/MODERNIZATION.md` | 现代化改造的思路、可行性与执行顺序 |

## 快速开始

```bash
# 把 BIOS 容器解成 1 MiB 原始镜像（PKWARE DCL 解压，自动校验 CRC）
python3 tools/cpqrom.py cp005041/CPQP2901.92F rom.bin

# iLO 镜像结构概览（只读，不修改）
python3 tools/ilo_image.py cp023366/ilo196.bin

# 回归测试（10 项，含逐字节往返校验）
python3 -m unittest discover -s tools -v
```

`tools/cpqrom.py` 的输出镜像 SHA-256 为
`88189508809a57c9fbc50afe13c7646f55fd6ea7298cbe0510df2737cec73314`。

## 三个核心结论

1. **BIOS 不是加密的**，是 PKWARE Data Compression Library 压缩的 16 × 64 KB
   容器（证据：`cqsfbase.dll` 里的 PKWARE 版权字符串）。已完整解出并可
   **逐字节无损重建**，修改后也能重新打包通过 CRC。
2. **iLO 1.96 是签名镜像**，引导块有 “Image validated” 逻辑，且 iLO 1 没有
   恢复开关——只做自动化刷写，不做二进制修改。
3. 这台机器是**纯 32 位**平台：Debian 12 i386 是现实上限；
   想要现代启动体验，用 **iPXE 链式引导**，不要动 BIOS。
