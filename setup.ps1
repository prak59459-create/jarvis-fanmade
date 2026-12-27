# Installs Python and what JARVIS is made of. The rest is done in the window, or here with --console.
# It can be run again at any time: what is there already stays.
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Set-Location $PSScriptRoot

function Find-Uv {
    $found = Get-Command "uv" -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { return $found.Source }
    return @("$env:USERPROFILE\.local\bin\uv.exe") | Where-Object { Test-Path $_ }
}

try {
    if (-not [Environment]::Is64BitOperatingSystem) { throw "64 ビット版の Windows が必要です。" }

    $uv = Find-Uv
    if (-not $uv) {
        Write-Host "uv（Python の管理）を入れています…"
        # The official installer, in a process of its own so that it can't change this one.
        powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex" | Out-Host
        $uv = Find-Uv
        if (-not $uv) { throw "uv を入れられませんでした。インターネットにつながっているか確認してください。" }
    }

    Write-Host "Python と部品を入れています…（1〜2 分）"
    & $uv sync --locked --no-dev
    if ($LASTEXITCODE) { throw "Python の部品を入れられませんでした。JARVIS が動いていたら終了して、もう一度実行してください。" }

    $env:PYTHONUTF8 = "1"
    if ($args -contains "--console") {
        & ".venv\Scripts\jarvis.exe" setup
        if ($LASTEXITCODE) { throw "準備が終わっていません。上の [NG] を確認して、もう一度 setup.bat を実行してください。" }
        Write-Host "準備ができました。jarvis.bat で起動します。" -ForegroundColor Green
    } else {
        Write-Host "JARVIS の画面を開きます。続きはそちらで行います。" -ForegroundColor Green
        Start-Process ".venv\Scripts\jarvisw.exe" -ArgumentList "--setup" -WorkingDirectory $PSScriptRoot
    }
} catch {
    Write-Host "$_" -ForegroundColor Red
    exit 1
}
