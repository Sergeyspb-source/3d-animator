@echo off
rem 3d-animator setup: a window that checks this computer, installs the missing programs (winget) and the chosen
rem engines, and checks at the end what works.
rem   install.bat          the whole way
rem   install.bat -Check   only the check of what is installed and works
rem Run it again any time: finished steps are skipped, other components can be added.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tool\install\wizard.ps1" %*
if errorlevel 1 pause
