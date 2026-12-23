# Windows 打包脚本
# 用法：在项目根目录执行  powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

Write-Host "== 1/5 检查 Python 版本 =="
$pyExe = $null
$pyArgs = @()
if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3.12 -c "import sys; assert sys.version_info >= (3, 12)" 2>$null
    if ($LASTEXITCODE -eq 0) { $pyExe = "py"; $pyArgs = @("-3.12") }
}
if (-not $pyExe -and (Get-Command python -ErrorAction SilentlyContinue)) {
    & python -c "import sys; assert sys.version_info >= (3, 12)" 2>$null
    if ($LASTEXITCODE -eq 0) { $pyExe = "python"; $pyArgs = @() }
}
if (-not $pyExe) { throw "未找到 Python 3.12+，请先安装并加入 PATH" }
& $pyExe @pyArgs -c "import sys; print(sys.version)"

Write-Host "== 2/5 创建虚拟环境 =="
if (-not (Test-Path ".venv")) { & $pyExe @pyArgs -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install --upgrade pip

Write-Host "== 3/5 安装依赖 =="
& .\.venv\Scripts\pip.exe install -r requirements.txt
& .\.venv\Scripts\pip.exe install "pyinstaller>=6.6"

Write-Host "== 4/5 运行测试（未通过则中止打包）=="
& .\.venv\Scripts\python.exe -m pytest -q
if ($LASTEXITCODE -ne 0) { throw "自动化测试未通过，按交付纪律不得打包" }

Write-Host "== 5/5 打包 =="
& .\.venv\Scripts\pyinstaller.exe --noconfirm --clean execution_fund.spec

Write-Host ""
Write-Host "打包完成：dist\执行款核算与分配工具\执行款核算与分配工具.exe"
Write-Host "交付前请在同一台机器上做断网运行验证：拔掉网线/关闭 Wi-Fi 后启动并完成一次核算与导出。"
