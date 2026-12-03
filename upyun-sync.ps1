<#
.SYNOPSIS
    小白数字空间 · 多吉云存储 (DogeCloud CDN) 静态资产一键同步脚本

.DESCRIPTION
    通过多吉云 API 将本地 assets/ 目录上传至标准型存储空间 xiaobaiyangji 的 /asite/assets/，
    使线上站点直接通过 https://guzhicdn.21212121.xyz/ 加载静态资源，并主动触发 CDN 目录刷新。
    密钥从环境变量 DOGE_ACCESS_KEY / DOGE_SECRET_KEY 或参数读取，不在脚本中硬编码凭据。
#>
param(
    [string]$Bucket = $(if ($env:DOGE_BUCKET) { $env:DOGE_BUCKET } else { "xiaobaiyangji" }),
    [string]$AccessKey = $env:DOGE_ACCESS_KEY,
    [string]$SecretKey = $env:DOGE_SECRET_KEY,
    [string]$RemoteDir = "/asite/assets/",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$ProjectRoot = $PSScriptRoot
$PyScript = Join-Path $ProjectRoot "upyun-sync.py"

Write-Host "=========================================================" -ForegroundColor Cyan
Write-Host " ☁️ 多吉云存储静态资产同步助手 (DogeCloud CDN Sync Tool)" -ForegroundColor Green
Write-Host "=========================================================" -ForegroundColor Cyan

if (-not (Test-Path $PyScript)) {
    Write-Error "未找到同步脚本: $PyScript"
    exit 1
}

if (-not $DryRun) {
    if ([string]::IsNullOrWhiteSpace($AccessKey)) {
        $AccessKey = Read-Host "请输入多吉云 AccessKey (或预先设置 `$env:DOGE_ACCESS_KEY)"
    }
    if ([string]::IsNullOrWhiteSpace($SecretKey)) {
        $sec = Read-Host "请输入多吉云 SecretKey" -AsSecureString
        $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
        try {
            $SecretKey = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
        } finally {
            [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
        }
    }
    if ([string]::IsNullOrWhiteSpace($AccessKey) -or [string]::IsNullOrWhiteSpace($SecretKey)) {
        Write-Error "缺少 DOGE_ACCESS_KEY / DOGE_SECRET_KEY，操作取消。"
        exit 1
    }
}

$pyArgs = @($PyScript, "--bucket", $Bucket, "--remote-dir", $RemoteDir)
if ($DryRun) {
    $pyArgs += "--dry-run"
} else {
    $env:DOGE_ACCESS_KEY = $AccessKey
    $env:DOGE_SECRET_KEY = $SecretKey
}

& python @pyArgs
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

if (-not $DryRun) {
    $testUrl = "https://guzhicdn.21212121.xyz/$($RemoteDir.Trim('/'))/images/521.png"
    try {
        $resp = Invoke-WebRequest -Uri $testUrl -Method Head -TimeoutSec 10 -UseBasicParsing
        Write-Host "✅ 验证通过：HTTPS 访问状态 $($resp.StatusCode) ($testUrl)" -ForegroundColor Green
    } catch {
        Write-Warning "验证警告: 暂时无法拉取测试链接 ($testUrl): $($_.Exception.Message)"
    }
}
