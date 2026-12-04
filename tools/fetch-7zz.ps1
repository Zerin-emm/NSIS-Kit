# =====================================================================
#  fetch-7zz.ps1 —— 从 myfreeer/7z-build-nsis 取带 NSIS 脚本反编译的 7zz.exe
#
#  为什么用它：
#    官方 7-Zip 自 15.05 起关闭了 NSIS_SCRIPT（NsisIn.h 里 '// #define NSIS_SCRIPT'），
#    官方 7z.exe 只能解文件、不产出 [NSIS].nsi；extra 的 7za.exe 连 NSIS 都不认。
#    该仓库用官方源码 + 打开该宏构建，构建脚本公开、release 带 digest，可校验。
#
#  用法：
#     .\tools\fetch-7zz.ps1                 # 用 deps.json 里记录的版本
#     .\tools\fetch-7zz.ps1 -Version 26.05
#     .\tools\fetch-7zz.ps1 -Version 26.05 -Force
# =====================================================================
param(
    [string]$Version,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$bin  = Join-Path $root 'bin'
$depsPath = Join-Path $root 'deps.json'
$deps = Get-Content $depsPath -Raw -Encoding UTF8 | ConvertFrom-Json

$dep = $deps.dependencies.'7-Zip'
if (-not $Version) { $Version = $dep.version }
$compact = $Version.Replace('.', '')

# deps.json 结构：primary_source（本仓库 release）优先，兼容 history 里的 source
$src = $dep.primary_source
if (-not $src) { $src = $dep.source }
if ($Version -ne $dep.version) {
    Write-Warning "版本 $Version 与 deps.json 记录的 $($dep.version) 不一致，脚本将按版本号推算 URL 并跳过哈希校验"
    $pkgUrl  = "https://github.com/myfreeer/7z-build-nsis/releases/download/$Version/$pkgName"
    $expected = $null
} else {
    $pkgUrl  = $src.asset_url
    if (-not $pkgUrl) { $pkgUrl = $src.package_url }
    $expected = $src.asset_sha256
    if (-not $expected) { $expected = $src.package_sha256 }
}
$pkgName = Split-Path $pkgUrl -Leaf

$work = Join-Path $env:TEMP "nsiskit-7zz-$compact"
if (Test-Path $work) { Remove-Item $work -Recurse -Force }
New-Item -ItemType Directory -Path $work -Force | Out-Null

Write-Host "[1/4] 下载 $pkgName ..." -ForegroundColor Cyan
$pkg = Join-Path $work $pkgName
Invoke-WebRequest -Uri $pkgUrl -OutFile $pkg -UseBasicParsing -TimeoutSec 600
$actual = (Get-FileHash $pkg -Algorithm SHA256).Hash.ToLower()
Write-Host "      $([math]::Round((Get-Item $pkg).Length/1MB,2)) MB  SHA256 $actual"

if ($expected -and $actual -ne $expected.ToLower()) {
    throw "包 SHA256 不匹配！期望 $expected，实际 $actual"
}
if ($expected) { Write-Host "      包哈希校验通过" } else { Write-Warning "未校验包哈希" }

Write-Host "[2/4] 取 7zz.exe ..." -ForegroundColor Cyan
# 来源有两种形态：
#   · 本仓库 release：7z2606-nsis-x64.7zz.exe（单个引擎，直接用）
#   · 社区整包：7z2605.7z（需解出 Bundles/Alone2/x64/7zz.exe）
if ($pkgName -match '\.7zz\.exe$') {
    $newExe = $pkg
    Write-Host "      单文件引擎，无需解包"
} else {
    $unpack = Join-Path $bin '7zz.exe'
    if (-not (Test-Path $unpack)) {
        $unpack = (Get-Command 7z.exe -ErrorAction SilentlyContinue).Source
    }
    if (-not $unpack) { throw "需要一个解包器（bin\7zz.exe 或 PATH 里的 7z.exe）" }

    $ext = Join-Path $work 'ext'
    & $unpack x $pkg "-o$ext" -y "Bundles\Alone2\x64\7zz.exe" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "解包失败，exit $LASTEXITCODE" }
    $newExe = Join-Path $ext 'Bundles\Alone2\x64\7zz.exe'
    if (-not (Test-Path $newExe)) { throw "包内找不到 Bundles\Alone2\x64\7zz.exe" }
}
$newHash = (Get-FileHash $newExe -Algorithm SHA256).Hash.ToLower()
Write-Host "      $([math]::Round((Get-Item $newExe).Length/1KB,0)) KB  SHA256 $newHash"

if ($Version -eq $dep.version -and $dep.output.'bin/7zz.exe') {
    if ($newHash -ne $dep.output.'bin/7zz.exe'.ToLower()) {
        throw "7zz.exe 哈希与 deps.json 记录不符！期望 $($dep.output.'bin/7zz.exe')"
    }
    Write-Host "      文件哈希与 deps.json 一致"
}

Write-Host "[3/4] 自检 ..." -ForegroundColor Cyan
& $newExe 2>&1 | Select-Object -First 1

Write-Host "[4/4] 安装到 bin\ ..." -ForegroundColor Cyan
if (-not $Force) {
    $ans = Read-Host "替换 bin\7zz.exe？(y/N)"
    if ($ans -ne 'y') { Write-Host '已取消'; return }
}
Copy-Item $newExe (Join-Path $bin '7zz.exe') -Force
Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue

Write-Host ''
Write-Host '已更新 bin\7zz.exe。若版本与 deps.json 不同，请同步：' -ForegroundColor Yellow
Write-Host "  dependencies.`"7-Zip`".version = $Version"
Write-Host "  primary_source.asset_sha256 = $actual"
Write-Host "  output.`"bin/7zz.exe`" = $newHash"
Write-Host '然后重编译安装包，并跑一次真实 NSIS 包确认能产出 [NSIS].nsi。'
