# Пренасяне на картите и историята в облачната база (Render). Пуска се с двоен клик или от PowerShell.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"
Write-Host ""
Write-Host "1. В Render отворете базата adblue-db -> бутон Connect (горе вдясно) -> раздел External" -ForegroundColor Cyan
Write-Host "2. Копирайте External Database URL (иконката за копиране)" -ForegroundColor Cyan
Write-Host "3. Тук: десен бутон на мишката (поставяне) и Enter. Текстът НЕ се вижда - това е нормално." -ForegroundColor Cyan
Write-Host ""
& .\.venv\Scripts\python.exe scripts\migrate_to_cloud.py
Write-Host ""
Read-Host "Натиснете Enter за затваряне"
