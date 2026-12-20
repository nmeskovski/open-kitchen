@echo off
cd /d "%~dp0"
where node >nul 2>nul || (echo Node.js is not installed. Get it from https://nodejs.org and run this again. & pause & exit /b 1)
set "PNPM=pnpm"
where pnpm >nul 2>nul || set "PNPM=npx -y pnpm@10"
if not exist node_modules (
  echo Installing packages, this takes a minute the first time...
  call %PNPM% install || (pause & exit /b 1)
)
if not exist .env.local copy .env.example .env.local >nul
rem Runs the board in its own minimized window. Close that window to stop it.
start "Imploa Factory board - keep open" /min cmd /k %PNPM% dev
timeout /t 8 /nobreak >nul
start "" http://localhost:3000
