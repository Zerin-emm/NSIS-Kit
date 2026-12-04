# NSIS-Kit 状态协议（给 agent / 脚本调用方）

NSIS-Kit 的定位不是「尽力解开一切的万能解包器」，而是**可判定的诊断器**：
每次调用都给出明确状态和下一步，调用方据此分支，而不是从一堆日志里猜。

## 1. 两种输出模式

```bash
NSIS-Kit extract PKG -o OUT --json     # stdout 只有 JSON，适合程序解析
NSIS-Kit extract PKG -o OUT            # 人读摘要 + 前 3 条 next_steps
```

人类可读信息永远走 stdout，错误细节走 stderr；`--json` 时 stdout 是纯 JSON（无前缀文字）。

## 2. 状态与退出码

| status | 退出码 | 含义 | 调用方该做什么 |
|---|---|---|---|
| `OK` | 0 | 完整解包，脚本已还原 | 直接用 `files/` 与 `[NSIS].utf8.nsi` |
| `OK_PARTIAL` | 0 | 解出了，但有告警 / 有可疑行 | 读 `sevenzip_warnings` 与 `encoding.suspect_count`，判断缺的是否关键 |
| `BLOCKED_NOT_NSIS` | 2 | 不是 NSIS（Inno/WiX/MSI/InstallShield…） | 换工具，不要在本工具上重试 |
| `BLOCKED_SIGNATURE_MISSING` | 3 | 找不到签名，但检测到 NSIS 特征 | 先 `--deep` 全扫；仍失败则是「签名被抹」，需头重建 |
| `BLOCKED_SIGNATURE_DAMAGED` | 4 | 签名在，头字段被改坏 | 先让 7zz.exe 直接读（它可能容错）；不行则按不变量修头 |
| `BLOCKED_DATA_INVALID` | 5 | 头看着合理，但数据块不是合法 NSIS | 确认 7z 判定类型；排除二次封装/加密；保留样本 |

**退出码是契约**，脚本里可以直接 `case $? in`。

## 3. next_steps 结构

`report.json` 与 `--json` 输出里都有：

```json
"next_steps": [
  {
    "auto": true,
    "action": "先确认 7z 认为它是什么",
    "command": "\"D:\\Tools\\NSIS-Kit\\bin\\7zz.exe\" l -slt \"PKG\"",
    "why": "签名与头字段都合理，但 7zz.exe 拒绝打开",
    "expected": "Type 若为 PE，说明 7z 把它当普通 PE"
  }
]
```

- `auto: true` —— agent 可以直接执行 `command`，不需要人参与
- `auto: false` —— 需要人判断或需要额外信息（原始包、同类样本、人工比对）
- `command` 可能为空字符串（纯判断类步骤）

**执行顺序**：从上往下，先跑 `auto: true` 的；拿到新证据后重新调用本工具，
而不是在同一步上反复试。

## 4. 决策树

```
status == OK
    └─ 结束，用结果

status == OK_PARTIAL
    ├─ sevenzip_warnings 含 "Data Error" / "Unexpected end"
    │    └─ 对比 sl 列表与 files/ 实际内容，找缺的条目
    └─ encoding.suspect_count > 0
         └─ 读 encoding.suspect_lines，人工核对那几行

status == BLOCKED_SIGNATURE_MISSING
    ├─ evidence.ndata_section == true 或 evidence.nullsoft_strings > 0
    │    └─ 判定为「NSIS 但签名被抹」→ 需要头重建（当前版本未实现）
    └─ 否则
         ├─ NSIS-Kit probe PKG --deep     （签名可能在 64MB 之后）
         └─ 7zz.exe l PKG                    （确认是不是别的打包器）

status == BLOCKED_SIGNATURE_DAMAGED
    ├─ 7zz.exe l PKG                        （7z 可能容错）
    └─ 仍失败 → 按不变量修 28 字节头（headerSize / arcSize / flags）

status == BLOCKED_DATA_INVALID
    ├─ 7zz.exe l -slt PKG                   （先确认 7z 判定的类型）
    ├─ 若怀疑人为改头 → 试 headerSize ∈ {首块偏移}、arcSize ∈ {文件剩余}
    └─ 仍不行 → 保留样本，别继续加特判

status == BLOCKED_NOT_NSIS
    └─ 7zz.exe l -slt PKG 看真实类型，换对应工具
```

## 5. 判定依据（便于交叉验证）

`report.json` 的 `probe` 段给出全部原始数据，agent 可以自己复核：

```json
"probe": {
  "found": true,
  "sig_offset": 79364,
  "flags_offset": 79360,
  "pe_overlay": true,
  "flags": 0,
  "header_size": 77518,
  "arc_size": 2454138,
  "compressed": true,
  "first_block_size": 93,
  "slice": [79360, 2533526],
  "candidates": [ ... ]
}
```

`slice` 就是喂给 7zz.exe 的区间；`candidates[].sane` 是头字段的合理性判断。

签名未命中时，`evidence` 段给出替代特征：

```json
"evidence": { "ndata_section": true, "nullsoft_strings": 3, "has_overlay": true }
```

## 6. 不该做的事

- 不要因为 `BLOCKED_*` 就换关键词重复调用同一命令——状态是确定的，重试不会变
- 不要在 `BLOCKED_DATA_INVALID` 上让 agent 自行"猜"偏移去暴力试，会淹没在噪声里
- 不要把 `OK_PARTIAL` 当失败：它通常已经给出 90%+ 的内容
- 不要指望还原出的 `.nsi` 能直接 `makensis` 重编译（见 README 边界表）
