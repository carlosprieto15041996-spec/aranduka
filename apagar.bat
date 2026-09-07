@echo off
chcp 65001 >nul
title Aranduka - apagar
cd /d "%~dp0"
python -m scripts.local apagar
ping -n 3 127.0.0.1 >nul
