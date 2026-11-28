@echo off
chcp 65001 >nul
title Stella Cloud — сервер
cd /d "%~dp0"
where node >nul 2>nul || (echo [!] Установи Node.js LTS: https://nodejs.org & start https://nodejs.org & pause & exit /b 1)
if not exist .env (
  copy .env.example .env >nul
  echo Первый запуск: открываю .env — впиши ADMIN_PASSWORD, OPENROUTER_API_KEY и ELEVENLABS_API_KEY, сохрани и закрой блокнот.
  notepad .env
)
echo.
echo Сервер запускается. Не закрывай это окно, пока сервер нужен друзьям.
echo Если Windows спросит про брандмауэр — разреши доступ (частные и публичные сети).
echo.
node server.js
pause
