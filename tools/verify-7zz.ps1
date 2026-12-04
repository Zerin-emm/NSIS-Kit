# =====================================================================
#  verify-7zz.ps1 —— 验证 7zz 能否反编译 NSIS 脚本
#
#  CI 与本地共用。核心断言：解官方 NSIS 安装器时必须产出 [NSIS].nsi。
#  这是"构建成功但功能没打开"的唯一有效拦截点。
#
#  用法：
#     .\tools\verify-7zz.ps1 -Exe .\bin\7zz.exe -Sample .\samples\7z2606-x64.exe
#     .\tools\verify-7zz.ps1 -Exe .\bin\7zz.exe -Sample x.exe -Keep
# =====================================================================
param(
    [Parameter(Mandatory = $true)][string]$Exe,
    [Parameter(Mandatory = $true)][string]$Sample,
    [switch]$Keep
)

$ErrorActionPreference = 'Stop'

if (-not (Test-Path -LiteralPath $Exe))    { throw "找不到引擎：$Exe" }
if (-not (Test-Path -LiteralPath $Sample)) { throw "找不到样本：$Sample" }

$verLine = (& $Exe 2>&1 | Select-Object -First 1)
Write-Host "引擎: $verLine"
Write-Host "样本: $Sample ($([math]::Round((Get-Item -LiteralPath $Sample).Length/1KB,0)) KB)"

$out = Join-Path $env:TEMP ("verify7zz-" + [guid]::NewGuid().ToString('N').Substring(0,8))
New-Item -ItemType Directory -Path $out -Force | Out-Null

try {
    # 1) 必须被识别为 Nsis
    $list = & $Exe l -slt $Sample 2>&1 | Out-String
    if ($list -notmatch 'Type = Nsis') {
        $t = [regex]::Match($list, 'Type = (\S+)').Groups[1].Value
        if (-not $t) { $t = '<未识别>' }
        throw "样本不是 NSIS 包（引擎识别为 Type = $t）。请用真正的 NSIS 安装器作样本。"
    }

    # 2) 解包
    & $Exe x $Sample "-o$out" -y | Out-Null
    if ($LASTEXITCODE -gt 1) { throw "解包失败，exit $LASTEXITCODE" }

    # 3) 关键断言：必须出现 [NSIS].nsi
    $nsi = Join-Path $out '[NSIS].nsi'
    if (-not (Test-Path -LiteralPath $nsi)) {
        throw "没有产出 [NSIS].nsi —— NSIS_SCRIPT 未生效（这正是官方 7z.exe 的行为）"
    }
    $nsiSize = (Get-Item -LiteralPath $nsi).Length
    if ($nsiSize -lt 1024) { throw "[NSIS].nsi 只有 $nsiSize 字节，疑似不完整" }

    # 4) 内容抽检：应含 NSIS 脚本特征
    $head = Get-Content -LiteralPath $nsi -Encoding UTF8 -TotalCount 12 | Out-String
    if ($head -notmatch 'NSIS script') {
        throw "[NSIS].nsi 内容不像 NSIS 脚本（缺少 'NSIS script' 头注释）"
    }

    $files = (Get-ChildItem $out -Recurse -File).Count
    Write-Host ""
    Write-Host "PASS  文件 $files 个，[NSIS].nsi $([math]::Round($nsiSize/1KB,1)) KB" -ForegroundColor Green
    Write-Host "      脚本首行: $(($head -split "`n")[0].Trim())"
    exit 0
}
catch {
    Write-Host ""
    Write-Host "FAIL  $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
finally {
    if (-not $Keep) { Remove-Item $out -Recurse -Force -ErrorAction SilentlyContinue }
    else { Write-Host "      保留输出: $out" }
}
