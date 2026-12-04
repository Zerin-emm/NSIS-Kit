# NSIS-Kit

**NSIS 安装包的定位 / 解包 / 脚本还原工具。**

给它一个 NSIS 安装包，它给你：解出来的全部文件、反编译出的 `[NSIS].nsi` 脚本、
以及一份说明「这个包能不能解、不能解时下一步该做什么」的结构化报告。

不重写 NSIS 解析器——LZMA 与 solid 流交给 7-Zip；本工具只做 7-Zip 不做或做不好的三件事：
**定位、编排、编码还原**。

---

## 为什么需要它

官方 7-Zip 自 **15.05** 起关闭了 NSIS 脚本反编译。源码写得很清楚
（`CPP/7zip/Archive/Nsis/NsisIn.h`）：

```c
/* If NSIS_SCRIPT is defined, it will decompile NSIS script to [NSIS].nsi file.
   The code is much larger in that case. */

// #define NSIS_SCRIPT        ← 官方默认注释掉
```

于是官方发行版的能力变成：

| 形态 | 解文件 | 反编译 `[NSIS].nsi` |
|---|---|---|
| 官方 `7z.exe` + `7z.dll` | ✅ | ❌ |
| 官方 extra 的 `7za.exe` | ❌ | ❌ |
| 本工具内置的 `7zz.exe` | ✅ | ✅ |

内置引擎来自姊妹仓库 **[7zz-Build](https://github.com/Zerin-emm/7zz-Build)**：
用官方源码 + 一行 patch 打开该宏后构建，每次发布前都会断言能产出 `[NSIS].nsi`。

## 与 7-Zip 的关系

```
ip7z/7zip（官方源码）
      │  每日 08:00 检查 · patch · 构建 · 断言
      ▼
7zz-Build  ──release(tag = 7-Zip 版本号)──▶  NSIS-Kit
      │                                         │  每日 09:00 轮询
      │                                         ▼ 打包 · 版本 +0.0.1
      └──────────────────────────────────▶  NSIS-Kit-Setup-x.y.z.exe
```

两个仓库职责分开：`7zz-Build` 产出通用二进制组件，`NSIS-Kit` 是产品。

## 安装

从 [Releases](https://github.com/Zerin-emm/NSIS-Kit/releases) 下载 `NSIS-Kit-Setup-x.y.z.exe`，
默认装到 `D:\Tools\NSIS-Kit`（可改）。安装器会：

- 释放 `NSIS-Kit.py`、`NSIS-Kit.cmd`、`bin\7zz.exe`、文档
- 可选加入系统 PATH
- 完成页显示实际安装的 7-Zip 引擎版本

**要求**：Windows 10+ / Python 3.9+（3.9 以上任意版本，只用标准库）。

## 快速开始

```bat
NSIS-Kit selftest                          自检（合成头部 + 引擎可用性）

NSIS-Kit probe   Package.exe               只看头部结构，输出 JSON
NSIS-Kit extract Package.exe -o OutDir     解包 + 还原脚本编码 + 写报告
NSIS-Kit fixenc  "[NSIS].nsi"              只修脚本编码
```

`extract` 的输出：

```
OutDir\
  files\                解出的原始文件（含 7z 生成的 [NSIS].nsi）
  [NSIS].utf8.nsi       编码还原后的脚本
  report.json           状态 / 头信息 / 编码统计 / 下一步
```

## 它是「可判定的诊断器」，不是万能解包器

每次调用都返回明确状态 + 机器可执行的 `next_steps`，而不是让你从日志里猜。

| status | 退出码 | 含义 |
|---|---|---|
| `OK` | 0 | 完整解包，脚本已还原 |
| `OK_PARTIAL` | 0 | 解出来了，但有告警 / 有可疑行 |
| `BLOCKED_NOT_NSIS` | 2 | 不是 NSIS（Inno/WiX/MSI/InstallShield…） |
| `BLOCKED_SIGNATURE_MISSING` | 3 | 找不到签名，但检测到 NSIS 特征 |
| `BLOCKED_SIGNATURE_DAMAGED` | 4 | 签名在，头字段被改坏 |
| `BLOCKED_DATA_INVALID` | 5 | 头看着合理，但数据块不是合法 NSIS |

`next_steps` 里每条都带 `auto` 标记：`true` 表示 agent 可直接执行，`false` 表示需要人介入。
完整契约见 **[docs/AGENT.md](docs/AGENT.md)**。

设计取舍：B/C 层（数据不完整 / 每个样本各自特殊）**不做"尽力兼容"**。
每兼容一个魔改样本都是特判，样本越多成本越高；而状态码 + 指引是 O(1) 成本。

## 能力边界

| 层 | 类型 | 覆盖 |
|---|---|---|
| A | 标准 NSIS 2/3、ANSI/Unicode、Deflate/LZMA/BZip2、solid 与非 solid、PE overlay、**裸 NSIS 流**、**前缀垃圾/GIF 伪装** | ✅ |
| B | arcSize 偏大、尾部轻微截断等数据不完整 | ⚠️ 能解，标 `OK_PARTIAL` |
| C | 签名被抹/改字、头字段被改、二次封装、加密加壳 | ❌ 明确报错并给出下一步 |

实测覆盖（33 个真实安装包）：签名命中 33/33，7zz 直接识别 32/33，
涵盖 `NSIS-3 Unicode` / `NSIS-Park` 修改版 / `LZMA:23~108m` / `solid` 与 `split`。

**还原出的 `.nsi` 不能直接 `makensis` 重编译**：`label_xxxx`、未展开的 `!include`
都是宏展开后的形态，要重打包得人工修。

## 开发

```powershell
# 拉取引擎（不随仓库提交）
.\tools\fetch-7zz.ps1

# 自检
python NSIS-Kit.py selftest

# 打包安装器（需要 Inno Setup 6+）
& 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe' installer\NSIS-Kit-setup.iss
```

发布流水线：每日 09:00 (Asia/Shanghai) 查询 7zz-Build 的 latest release，
版本不一致则重新打包并把 `MyAppVersion` patch 位 +1，发布 release 后回写 `deps.json`。

## 文档

- [docs/README.md](docs/README.md) —— 详细用法、输出结构、引擎选型
- [docs/AGENT.md](docs/AGENT.md) —— 状态协议、退出码、决策树（给 agent / 脚本调用方）
- [deps.json](deps.json) —— 依赖版本、来源、哈希、策略

## 许可

- **本工具自身代码**：许可证待定（仓库公开前需补 `LICENSE`）
- **内置的 `7zz.exe`**：7-Zip 的编译产物，分发时附带
  [docs/7-Zip-License.txt](docs/7-Zip-License.txt)（LGPL + unRAR 条款）。
  注意这是**聚合分发**（独立可执行文件，未链接进本工具），不触发 LGPL 传染。
