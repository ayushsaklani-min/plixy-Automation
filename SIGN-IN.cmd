@echo off
setlocal
cd /d "%~dp0"
title ChatGPT Plus sign-in
echo Checking the private ChatGPT profile. This can take a minute.
py -3.12 -B -m crew.signin
pause
