@echo off
rem Lancé par le Planificateur de tâches toutes les 30 minutes.
rem Le robot décide lui-même s'il est dans sa fenêtre (sinon il s'arrête aussitôt).
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONWARNINGS=ignore
".venv\Scripts\python.exe" -m robot.robot_du_jour >> "resultats\logs\planificateur.log" 2>&1
