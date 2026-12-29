@echo off
setlocal
cd /d "%~dp0"
title Key for Instinct
py -3.12 -B -m crew key
pause
