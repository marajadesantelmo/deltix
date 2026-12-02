@echo off
rem Lo corre el Programador de tareas de Windows (tarea "Deltix - Pronostico SHN").
rem Baja el pronostico mareologico del SHN con Chrome y lo sube al server.
rem Necesita la sesion iniciada: abre un Chrome de verdad, headless no pasa.
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
echo. >> enviar_pronostico.log
echo ===== %date% %time% >> enviar_pronostico.log
"C:\Users\facun\anaconda3\python.exe" enviar_pronostico.py >> enviar_pronostico.log 2>&1
