# 第三方素材与许可

本项目自身代码（`tools/`、`build.sh`）用于分析与修改你自己拥有的 DL380 G3 固件。
仓库不分发任何 HP/Compaq 二进制；`cp005041/`、`cp023366/` 是你上传的原始包。

## 字体：GNU Unifont（经 UnifontEX 构建）

中文化所需的 16×16 点阵汉字来自 GNU Unifont，通过 UnifontEX 的 BDF 构建获取。

* 上游：<https://github.com/stgiga/UnifontEX>（`UnifontExMono-16.bdf`）
* 原始项目：<https://unifoundry.com/unifont/>
* 版本：GNU Unifont 15.0.06（UnifontEX"最终版"构建）
* 许可：**GNU GPL v2 或更高版本，含字体嵌入例外（font exception）**

字体例外条款的含义：把该字体的字形**嵌入**到文档或固件中，不会使该文档/固件
本身变成 GPL 覆盖的作品。因此本仓库构建出的 BIOS 镜像不因使用 Unifont 字形
而需要开源；但字体本身若被再分发，仍需遵守 GPL。

### 上游要求的署名

```
Copyright (c) 1998-2023 Roman Czyborra, Paul Hardy, Qianqian Fang,
Andrew Miller, Johnnie Weaver, David Corbett, Nils Moskopp,
Rebecca Bettencourt, Minseo Lee, stgiga, et al.

GNU Unifont is free software; you can redistribute it and/or modify it
under the terms of the GNU General Public License as published by the
Free Software Foundation; either version 2 of the License, or (at your
option) any later version, with the addition of the following exception:

  As a special exception, if you create a document which uses this font,
  and embed this font or unaltered portions of this font into the
  document, this font does not by itself cause the resulting document to
  be covered by the GNU General Public License.

  This exception does not however invalidate any other reasons why the
  document might be covered by the GNU General Public License.
```

### 本仓库的处理方式

* **不提交字体文件**。`tools/get_unifont.py` 在构建时按需下载到
  `tools/.cache/`（已在 `.gitignore` 中）。
* 只有**实际用到的几十个汉字**（本次 49 个）会被烤进 BIOS 镜像。
* 镜像中不含字体的其余部分，也不含字体的程序代码。

## 其他

* `tools/pkware_dcl.py` 的 PKWARE DCL "implode" 解码器为独立实现（参考公开格式说明）。
* ROM 中的 HP/Compaq 文本与商标归 Hewlett Packard Enterprise 所有；
  修改镜像仅供个人在自有设备上使用。
