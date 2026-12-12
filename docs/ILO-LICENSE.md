# iLO 1 许可证：能不能拿到、拿哪种、怎么装

<!-- 目标读者：手上有一台没许可的 DL380 G3，想解锁虚拟介质和图形控制台。 -->

## 先说结论

| 问题 | 答案 |
|---|---|
| 网上那些"iLO Advanced 密钥"能用吗？ | **基本不能。** 绝大多数是 iLO 2/3/4/5 的，iLO 1 会直接拒绝 |
| 有没有合法的免费途径？ | **有**：HPE 官方 90 天评估许可，可以在线自助申请 |
| 评估许可从下载算还是从安装算？ | **从安装算**（90 天）。但起算点是 iLO 自己的时钟，所以**装之前必须先校准时钟**，见 §2.3b |
| 评估许可会用掉什么？ | 一台机器**只能装一次**评估许可，之后不能再装 |
| 不装许可能刷 BIOS 吗？ | **能**，但换一条路——见 `HOWTO-ILO.md` §5.3 和 `RECOVERY.md` |
| 许可密钥在软件里能伪造吗？ | **不能**，见下面 §5 |

**最关键的两条**，都会让那个"只能装一次"的许可彻底浪费：

1. **先校准 iLO 时钟**，再装许可。一台长期断电的 G3 可能停在 2003 年；
   在错时钟上装许可，等你把时间调对，许可当场过期。
2. **先跑 `ilo_license.py detect`** 确认固件版本和当前许可状态，
   再跑 `check` 确认密钥格式。装错格式的密钥同样等于浪费。

顺序是：**校时钟 → detect → check → install**。

---

## 1. 为什么会踩坑：iLO 1 的三道门

### 1.1 密钥按代隔离

iLO 的许可密钥是 **25 个字符、五组五码**（`xxxxx-xxxxx-xxxxx-xxxxx-xxxxx`）。
格式从 iLO 1 到 iLO 5 **完全一样**，所以看起来"通用"——
但 **iLO 1 只接受为 iLO 1 签发的密钥**。

网上流传最广的那几个密钥（`35DPH-…`、`35SCR-…`）是给 iLO 2 的。
把它们填进 DL380 G3，iLO 会返回 `License Key Installation Rejected`，
或者干脆什么都不发生、页面刷新回原样。

有 HPE 论坛帖明确记录过这个混淆：
> *"iLO2 Advanced Pack License support iLO version 1 or not? … iLO2 has a
> different feature set. You cannot get iLO2 features from an original iLO
> processor."*
> — HPE Community, "iLO2 Advanced Pack License support iLO version 1 or not?"（2009）

### 1.2 老固件会"静默吞掉"密钥

如果 iLO 固件太老（大约 1.60 以前），输入正确的密钥后，
**页面只是刷新，不报错也不生效**。HPE 论坛上有个很典型的案例：
iLO 1.41 输密钥无反应，升级到 1.91B 之后**同一个密钥立刻生效**。

这台机器应该是 1.96（`cp023366/ilo196.bin` 就是 1.96），
所以这一条大概率不适用——但**先确认**，别赌：

```bash
python3 tools/ilo_license.py detect --host <ilo-ip>
```

### 1.3 评估许可一台机器只能用一次

HPE 的规则是：评估许可**每个 iLO 系统只能安装一次**，
固件不会接受重新申请。所以：

> 不要在没确认密钥格式对不对的情况下，把评估许可填进去"试一下"。

---

## 2. 合法途径：HPE 官方 90 天评估许可

**这是唯一推荐的免费途径**，HPE 自己提供，不需要买任何东西。

### 2.1 申请地址

```
https://www.hpe.com/info/tryilo
```

这个别名会跳转到 My HPE Software Center 的产品页：

```
https://myenterpriselicense.hpe.com/cwp-ui/product-details/ILO_EVAL/-/sw360_eval_customer
```

产品名：**HPE iLO Advanced 90 Day Evaluation License for HPE Servers**
产品号：`ILO_EVAL`

### 2.2 需要准备什么

- 一个 **HPE Passport 账号**（免费注册）
- 公司名（表单里要填，个人使用可以填自己的名字）
- 一个能收邮件的邮箱

### 2.3 流程

1. 打开上面的地址，登录 HPE Passport
2. 在产品页点 **Get License** / **Go To Download Page**
3. 填公司名和可选信息，接受许可条款
4. HPE 发一封邮件（含订单确认号）
5. 在 "Software downloads and licenses" 页面点 **Download**
6. 下载到一个 **PDF**，里面有 5×5 的许可密钥

> 这个 PDF 就是 `Z7550-00528` 那类文档。里面会写：
> *"This HPE Free Evaluation Key is for your express use and restricted by
> the Terms of Service agreed to upon registration… You may not distribute,
> sell, provide, share, sublicense, or otherwise transfer this license."*
>
> 所以：**密钥不能转贴，也不能从我这里拿**——不是我不给，是它绑定申请者，
> 而且每一份都是唯一的。

### 2.3b 从下载算还是从安装算？（直接回答）

**从安装算。** 准确地说：起算点是你把密钥 `set /map1 license=...` 装进 iLO
的那一刻，不是 HPE 发给你下载链接的那一刻。

但 HPE 的**两份官方文件写的是不同的话**，所以这个疑问很合理：

| 文件 | 原文 | 起算点 |
|---|---|---|
| iLO 授权指南（iLO 4/5/6/7 各版本） | *"expires **90 days after the installation date**"* | **安装日** |
| 评估许可欢迎函（`Z7550-00528`，2023-02 第 3 版） | *"expires 90 days **from the time you obtain your key** from Hewlett Packard Enterprise"* | **取得日** |

技术上**只可能是安装日**：密钥是一串 25 个字符，本身不含申请时间戳，
iLO 1 又完全离线、不可能回连 HPE 查询签发日期。设备只能做一件事——
把"装上这一天的日期"写进 NVRAM，然后跟自己的时钟比。
所以欢迎函那句 *"from the time you obtain your key"* 是**行政口径**
（它假设你会立刻装），不是技术实现。

**所以真正的答案要带一个警告**：起算点是 iLO 自己的时钟，
而 iLO 1 没有 NTP，时钟只能靠人设或电池维持。

### 2.3c 这个坑比"从哪天算"严重得多

一个实际案例（HPE 论坛，2010）：

> *"iLO3 60-day evaluation key expired after one day"*

原因不是 HPE 算错了，而是操作顺序错了——**先装密钥，后改时钟**。
机器出厂时钟是错的，装完许可再去校正时间，许可当场就过期了。
另一个用户复述得更清楚：

> *"You get a server with the wrong time, you install the evaluation license,
> updated the clock, then the license expires."*

**对你这台 G3 来说这条风险特别高。** 一台 2003 年的机器如果长期断电，
CMOS 电池很可能已经没电，iLO 起来时可能是 2003 年甚至更早。
在这种时钟上装评估许可，等你把时间调对，许可立刻作废——
而评估许可**一台机器只能装一次**，这就等于彻底浪费了。

还有个更隐蔽的后果：iLO 的**许可证校验本身就依赖时钟**。
HPE 的故障排查文档把 *"the iLO date and time settings are incorrect"*
列为 `License Installation Failed` 的成因之一。也就是说时钟错的时候，
**密钥可能根本装不进去**。

#### 装之前必须先做这一件事

```bash
python3 tools/ilo_license.py detect --host <ilo-ip>
```

它会读 `date` 并把时钟纳进判断。时钟可疑时会直接警告：

```
iLO clock: 2003-11-05
  !! iLO thinks it is 2003. An evaluation key installed with a clock this far
     back expires the moment the clock is corrected.

  Fix the clock BEFORE installing the evaluation key.
  A G3 whose coin cell went flat boots with a 2003 clock;
  set the date in the RBSU, or correct it and then power-cycle
  the server so iLO picks it up, and re-run this check.
```

时钟正常时才继续。正常的情况下工具会顺带说明：

```
iLO clock: 2026-12-11
  looks sane. Install the key from a clock you can
  trust: the term is counted from the installation date.
```

#### 正确的操作顺序

```
1. 开服务器，进 RBSU（F9）把日期时间设对
2. 存盘重启，让 iLO 从主机同步到正确时间
3. detect 确认 iLO 时钟已经正确        ← 关键，别跳过
4. 才装评估许可
5. 立刻核对剩余天数
```

顺序颠倒（先装许可后改时钟）的代价是：许可过期，且不能再申请第二次。

#### 装完怎么确认到期日

网页 `Administration → Licensing` 会显示许可状态；CLP 侧：

```
show /map1/license
```

iLO 1 的 CLP 输出字段有限，如果看不到明确的到期日，就用安装日自己算：

```bash
python3 -c "import sys;sys.path.insert(0,'tools');import ilo_license as L;print(L.evaluate_expiry((2026,12,11),(2026,12,11)))"
# {'installed': datetime.date(2026, 12, 11),
#  'expires':   datetime.date(2027, 3, 11),
#  'days_left': 90}
```

#### 关于 60 天还是 90 天

两个数字都是官方的，不是谁写错了：

- **90 天**：现行规则。HPE 在 **2023 年 3 月**把评估期从 60 天改成 90 天
  （iLO 授权指南的修订记录里有这一条：*"Updating the license term from
  60 days to 90 days"*）。
- **60 天**：2023 年 3 月之前的所有文档，包括网上大量转载的
  `Z7550-00528` 第 1/2 版。

**你这次申请到的会是 90 天**（除非拿到的是旧存货）。看到"60 天"的文章
不用怀疑，那是旧版。

### 2.3d 另一个容易忽略的细节：评估许可可能按"席位"算

早期评估许可欢迎函写的是 *"Number of Licenses: 10 … This same license key
can be used for 10 ProLiant servers at one time"*——**一个密钥 10 台机器**。
较新的描述则是 *"You will receive a one-time key per server"*。

这个差异对你的实际影响：如果你有多台 G3 想一起解锁，**先用同一把钥匙试第二台**。
能装上就省事，装不上再各自申请。这不消耗额外许可——被拒绝的安装不算数。

### 2.4 这个许可能支持 iLO 1 吗

HPE 的 90 天评估页写的支持范围是
"All ProLiant Servers (DL, ML, Easy Connect, Moonshot, Microserver Gen 8 only)"，
没有写"Gen8 及以上"。历史上这个评估密钥在 iLO 2/3/4 上都验证过可用。

对 **iLO 1** 没有任何官方声明说支持，也没有说反对。
现实判断：

- **值得一试**——因为它是免费的，而且是唯一合法的途径
- **但先做 §3 的检查**，不要盲装
- 如果被拒绝，iLO 会明确回 `License Key Installation Rejected`，
  这次失败**不会**消耗掉这个许可（许可被拒绝 = 没装上）

### 2.5 如果真的装不上

那就走**不需要许可**的路线，这是本仓库一直在做的事：

| 目标 | 无许可的做法 |
|---|---|
| 刷 BIOS | 虚拟软驱（虚拟介质是许可功能 ❌）→ 改用 **ROMPAQ 恢复模式**，见 `RECOVERY.md` |
| 看 POST 画面 | 接物理显示器；或用 §3 的开源 Web 控制台（部分实现在无许可下也能出画面） |
| 电源/传感器/日志 | SSH + CLP、IPMI，全部免费 ✅ |
| 装系统 | PXE 网络引导（`PXE.md`），不需要虚拟光驱 ✅ |

**PXE 是被低估的一条路**：网络引导不是许可功能，G3 的 BIOS 原生支持从 NIC 启动。
如果只是要"把某个东西塞进这台机器跑起来"，PXE 比虚拟介质更省事。

---

## 3. 装许可之前：先做这两步

### 3.1 确认固件版本和当前许可状态

```bash
python3 tools/ilo_license.py detect --host 192.168.1.50
```

它做的事情等价于：

```
ssh -o MACs=hmac-sha1 Administrator@192.168.1.50
> show /map1/firmware1
> show /map1/license
> show /map1
```

判断标准：

- 固件 **≥ 1.60**：可以直接装
- 固件 **< 1.60**：先升到 1.96（`cp023366/ilo196.bin`），否则密钥会被静默吞掉
- 状态显示 `Licensed` / 有 `License Key`：**已经装过了**，别再浪费评估许可
- 状态显示 `Not Licensed`：干净的，可以装

### 3.2 校验密钥的形状（离线，不碰设备）

拿到 PDF 里的密钥后，先跑一遍：

```bash
python3 tools/ilo_license.py check 247RH-ZPJ8S-7B17D-FCE55-DDD17
```

它会做三件事：

```
input   : 247RH-ZPJ8S-7B17D-FCE55-DDD17
normalised: 247RH-ZPJ8S-7B17D-FCE55-DDD17
shape   : ok (25 characters, 5x5)
note    : starts with '2' -- the pre-2005 format used by the original
          iLO Advanced Pack, i.e. the right era for a G3. ...
```

1. **归一化**：吃掉空格、短横线、大小写差异（从 PDF 复制常带这些东西）
2. **字母表校验**：iLO 密钥用的是排除 `I L O U` 的 32 进制字母表，
   所以出现这四个字母一定是抄错了。工具会直接告诉你应该是哪个：

   ```
   result  : REJECTED
     - contains character(s) 'O' that never appear in an iLO key
     - did you mean 247RH-ZPJ8S-7B17D-FCE55-DDD10 ?
   ```

   **这是最实用的一条**：绝大多数"密钥无效"是抄写错误，不是密钥本身的问题。

3. **年代提示**：以 `2` 开头的密钥是 2005 年 6 月之前的旧格式，
   也就是原版 iLO Advanced Pack 的格式——正好对应 G3 这个年代。
   不是 `2` 开头的是新格式，iLO 1 在 ≥1.60 固件上也接受，
   但**必须是为 iLO 1 签发的**才行，形状看不出来。

---

## 4. 安装

### 4.1 用工具（推荐）

```bash
python3 tools/ilo_license.py install \
    --key 247RH-ZPJ8S-7B17D-FCE55-DDD17 \
    --host 192.168.1.50 \
    --outdir build/ilo
```

这会生成两个文件：

- `build/ilo/license.clp` —— CLP 脚本，走 SSH
- `build/ilo/license.xml` —— RIBCL，走 CPQLOCFG/HPONCFG（老 Windows 工具）

然后手动应用，或者加 `--apply` 让工具直接跑：

```bash
ssh -o MACs=hmac-sha1 Administrator@192.168.1.50 < build/ilo/license.clp
```

脚本内容：

```
show /map1/firmware1
set /map1 license=247RH-ZPJ8S-7B17D-FCE55-DDD17
show /map1/license
reset /map1
```

**最后一行 `reset /map1` 是必须的**——它重启的是 iLO（不是服务器），
不重启许可不会生效。这是很多人"装了但没用"的原因。

### 4.2 手工（网页）

如果还能打开网页界面：

`Administration` → `Licensing` → 把 5×5 密钥填进 `Activation Key` →
`Install` → 确认 → 重启 iLO

### 4.3 验证

```bash
ssh -o MACs=hmac-sha1 Administrator@192.168.1.50 'show /map1/license'
```

期望看到 `License Type = iLO Advanced` 之类，以及 `Not Licensed` 消失。

然后最关键的一步——**试虚拟介质能不能挂**：

```
vm floppy insert http://192.168.1.10:8000/recovery.img
```

如果不再报 `feature not licensed`，许可就成功了。
之后按 `HOWTO-ILO.md` §4 继续。

---

## 5. 为什么不能"自己算出"一个密钥

这一点必须讲清楚，因为网上有大量 `keygen` 和"万能密钥"的说法。

### 5.1 密钥不是纯算法生成的

iLO 的许可验证涉及**签发记录**。HPE 在密钥格式里嵌了
签发批次信息（这就是"2005 年 6 月格式变更"的含义），
并且 iLO 4 之后的固件还会**回连 HPE 校验密钥**——
论坛里记录过用来源不明的密钥升级固件后，
iLO 被**重置为出厂状态、所有用户被清空**的案例。

iLO 1 不联网校验（它没有那个能力），但这不改变一个事实：
**非授权密钥违反许可协议**。这份文档不提供、不生成、不转贴密钥。

### 5.2 那些"能用"的公钥密钥怎么办

网上的公钥密钥（`247RH-…`、`35DPH-…`）之所以有人报告"能用"，
是因为它们是**真实签发过的密钥**，被泄漏出来反复使用。
这类密钥：

- 可能随时被 HPE 吊销
- 违反 HPE 的 EULA（属于"share, sublicense, or otherwise transfer"）
- 用在你的机器上，出问题时你没有任何支持依据

我不转贴它们。但我会告诉你**怎么在 30 秒内判断你手上的密钥是不是这一类**：

```bash
# 如果它出现在搜索引擎里，它就是泄漏的
python3 tools/ilo_license.py check <你的密钥>
```

---

## 6. 一句话决策树

```
想要虚拟介质 / 图形控制台
│
├─ 能注册 HPE Passport？
│   └─ 是 → 申请 90 天评估许可（§2）
│            ├─ 先 detect 确认固件 ≥1.60、当前无许可
│            ├─ 先 check 确认密钥形状
│            ├─ install + reset /map1
│            └─ 被拒绝？→ 走下面
│
└─ 拿不到 / 被拒绝
    ├─ 只是想刷 BIOS      → ROMPAQ 恢复模式（RECOVERY.md），不需要许可
    ├─ 想装系统           → PXE 网络引导（PXE.md），不需要许可
    ├─ 想远程开机/看日志   → SSH + CLP / IPMI，永远免费
    └─ 想要图形画面        → 物理显示器 + 键鼠，或 §3 的开源 Web 控制台
```

**核心判断：许可只影响"远程挂镜像"和"远程看画面"这两件事。
这两件事都有不需要许可的替代方案，所以拿不到许可不是死路。**

---

## 附：工具速查

```bash
# 只看形状，不碰设备
python3 tools/ilo_license.py check <KEY>

# 问设备要固件版本和许可状态
python3 tools/ilo_license.py detect --host <ilo-ip>

# 生成安装脚本（不执行）
python3 tools/ilo_license.py install --key <KEY> --host <ilo-ip> --outdir build/ilo

# 生成并直接执行
python3 tools/ilo_license.py install --key <KEY> --host <ilo-ip> --apply
```
