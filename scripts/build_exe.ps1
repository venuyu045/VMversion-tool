# 在 Windows PowerShell 中运行：把 mcpackup 打包为单文件 exe
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path ".\mcpackup")) { throw "请在项目根目录运行本脚本" }
python -m pip install --upgrade pyinstaller
python -m PyInstaller --noconfirm --onefile --name mcpackup `
  --collect-submodules mcpackup `
  --hidden-import mcpackup.web_assets `
  mcpackup\__main__.py
Write-Host "完成：dist\mcpackup.exe"
Write-Host "使用：dist\mcpackup.exe web"
