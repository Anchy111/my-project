@echo off
cd /d "%~dp0"
python -c "import psutil,pathlib; root=pathlib.Path.cwd(); procs=[p for p in psutil.process_iter(['name']) if (p.info['name'] or '').lower()=='python.exe' and p.cmdline()[1:2]==['preview.py'] and pathlib.Path(p.cwd())==root]; print('Preview processes:',len(procs)); [p.terminate() for p in procs]"
if errorlevel 1 pause
