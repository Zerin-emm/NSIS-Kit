# NSIS-Kit

NSIS 安装包的**定位 / 解包 / 脚本编码还原**工具。

不重写 NSIS 解析器——LZMA 与 solid 流交给 7-Zip 完整版（`7zz.exe`），
本工具只做三件 7-Zip 不做或做不好的事：

1. **定位**：扫 `EF BE AD DE` + `NullsoftInst` 签名，解析 28 字节 firstheader，
   算出该切哪一段（PE overlay 与裸 NSIS 流都认）。
2. **编排**：调 `7zz.exe` 列表 / 解包 / 取 `[NSIS].nsi`，输出统一目录与 JSON 报告。
3. **编码还原**：7z 对 `Unicode false` 的包做「原始 ANSI 字节透传」写进 UTF-8 文件，
   这里按行探测 codepage（该行所属 `; LANG:` 段的 codepage 优先，CP932/949 降权），
   重新解码为真正的 UTF-8，并把无法还原的行**明确标出来**。

## 用法

```bat
NSIS-Kit probe   Package.exe                  只分析头部，输出 JSON
NSIS-Kit probe   Package.exe -d --hash        全文件扫描 + SHA256
NSIS-Kit extract Package.exe -o OutDir        解包 + 修编码 + 写 report.json
NSIS-Kit fixenc  "[NSIS].nsi" -o fixed.nsi    只修脚本编码
NSIS-Kit selftest                             自检
```

`extract` 输出结构：

```
OutDir\
  files\              7zz.exe 解出的原始文件（含 7zz.exe 自己生成的 [NSIS].nsi）
  [NSIS].utf8.nsi     编码还原后的脚本
  report.json         头信息 / 策略 / 文件数 / 编码统计 / 可疑行
  _work\              仅当需要切段时存在
```

## 依赖

> **给调用方 / agent**：本工具是「可判定的诊断器」而不是万能解包器。
> 每次调用返回 `status` + `next_steps`，遇到 B/C 层不硬猜、直接给出下一步。
> 状态与退出码契约见 [AGENT.md](AGENT.md)。

- **Python 3.9+**（只用到标准库）
- **7-Zip 引擎**：`bin\7zz.exe`（单文件静态链接），随包附带

### 引擎来自 7zz-Build

| 形态 | 来源 | 解文件 | 反编译脚本 | 结论 |
|---|---|---|---|---|
| `7zz.exe` | [7zz-Build](https://github.com/Zerin-emm/7zz-Build)（官方源码 + patch） | ✅ | ✅ | **采用** |
| `7z.exe` + `7z.dll` | 官方安装器 | ✅ | ❌ | 不可用 |
| `7za.exe` | 官方 extra 包 | ❌ | ❌ | 不可用 |

关键事实在 `NsisIn.h:18-21`：

```
/* If NSIS_SCRIPT is defined, it will decompile NSIS script to [NSIS].nsi file.
   The code is much larger in that case. */

// #define NSIS_SCRIPT        ← 官方默认注释掉
```

官方为体积关闭了脚本反编译，extra 的 `7za.exe` 连 NSIS 格式都不认，
Windows 又没有官方 `7zz.exe`。所以要同时拿到「解包」与「脚本反编译」，
只能从官方源码构建并显式打开该宏——这件事已拆到独立仓库 **7zz-Build**，
本仓库通过其 release 消费（tag = 7-Zip 版本号）。

同步方式：每日 09:00 (Asia/Shanghai) 查询 7zz-Build 的 latest release，
与 `deps.json` 记录的版本比对，不一致即重新打包。
## 已验样本

| 样本 | 特征 | 结果 |
|---|---|---|
| TDM Fast 5.0.2 | PE overlay、solid LZMA、Unicode true | 直接解，10 个文件，脚本已是 UTF-8 |
| wps-nsis.bin | **裸 NSIS 流**（无 PE） | 直接解，8 个文件 |
| WPS 官方安装器 | zlib、`Unicode false`、4 语言段 | 脚本还原；仅 1 行原始字节已损坏被标出 |
| SteamTools 1.8.30 | 标准 NSIS | 直接解 |
