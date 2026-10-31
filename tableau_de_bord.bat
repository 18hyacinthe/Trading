@echo off
rem Ouvre le tableau de bord en temps réel dans le navigateur (http://127.0.0.1:8080).
rem Laisse cette fenêtre ouverte tant que tu utilises le tableau de bord.
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONWARNINGS=ignore
".venv\Scripts\python.exe" -m robot.web
pause
