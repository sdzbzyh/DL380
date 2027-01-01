@echo off
rem Collect read-only BIOS/flash diagnostics from the DL380 G3 into
rem C:\DL380INFO.  Pure cmd.exe -- no Python, no third-party tools,
rem nothing is flashed or written outside that folder.
rem Run it from an Administrator cmd prompt on the target server,
rem then copy C:\DL380INFO to the iLO virtual floppy (A:) or a share.
setlocal
set OUT=C:\DL380INFO
if not exist %OUT% mkdir %OUT%

echo === CPQSYSTEM tree === > %OUT%\cpqsystem.txt
dir C:\CPQSYSTEM /s >> %OUT%\cpqsystem.txt 2>&1

echo === FWBACKUP (usually absent on redundant-ROM G3) === >> %OUT%\cpqsystem.txt
dir C:\CPQSYSTEM\FWBACKUP\SYSTEM >> %OUT%\cpqsystem.txt 2>&1

echo === flash logs === >> %OUT%\cpqsystem.txt
if exist C:\CPQSYSTEM\LOG\*.LOG copy /y C:\CPQSYSTEM\LOG\*.LOG %OUT%\ >> %OUT%\cpqsystem.txt 2>&1
if exist C:\CPQSYSTEM\FWBACKUP\SYSTEM\*.* copy /y C:\CPQSYSTEM\FWBACKUP\SYSTEM\*.* %OUT%\ >> %OUT%\cpqsystem.txt 2>&1

systeminfo > %OUT%\systeminfo.txt 2>&1

echo Done. Results in %OUT% -- copy that folder to A: (iLO virtual
echo floppy) or a network share, and note the ROM dates shown by
echo RBSU (F9 - Advanced Options - ROM Selection) and by the
echo CPQSETUP installer dialog (do NOT click Install).
pause
