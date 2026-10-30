@echo off
setlocal
set PYTHONUNBUFFERED=1
"%~dp0..\..\.venv\Scripts\python.exe" -m quant_brain.mcp.stdio %*
