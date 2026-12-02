# run_create_ws.ps1 -- build both bare-metal ELFs with the Vitis Python API.
# Uses `vitis` from PATH (open a Vitis command prompt, or run settings64.bat first). Log: logs\create_ws.log
# Optional: $env:GPS_M5_WS = "D:/vws/gps_m5"   (workspace path; must contain no spaces)
# Then: python make_boot.py   (packages deploy\<board>\BOOT.BIN)
Set-Location $PSScriptRoot
New-Item -ItemType Directory -Force logs | Out-Null
$vitis = (Get-Command vitis -ErrorAction SilentlyContinue).Source
if (-not $vitis -and $env:XILINX_VITIS) { $vitis = Join-Path $env:XILINX_VITIS "bin\vitis.bat" }
if (-not $vitis) { $vitis = "C:\AMDDesignTools\2026.1\Vitis\bin\vitis.bat" }
& $vitis -s create_ws.py > logs\create_ws.log 2>&1
"exit $LASTEXITCODE" | Out-File logs\create_ws.done
Get-Content logs\create_ws.log -Tail 6
