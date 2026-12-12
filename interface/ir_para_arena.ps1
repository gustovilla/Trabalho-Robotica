# Ground station na arena, "para sempre": mantém o PC na ARENA-5G e a interface ligada (religa se cair).
# Uso, na pasta do projeto:  powershell -ExecutionPolicy Bypass -File interface\ir_para_arena.ps1
# Ctrl+C fecha tudo.
Set-Location (Split-Path $PSScriptRoot -Parent)
& ".venv-base\Scripts\python.exe" -u "interface\arena_sempre.py"
