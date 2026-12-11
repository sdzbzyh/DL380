**************************************************************************

     H E W L E T T - P A C K A R D   P R O L I A N T   S E R V E R S

                 Online ROM Flash Component for Windows

**************************************************************************

1.  INTRODUCTION

    The Online ROM Flash Component for Windows provides the ability
    to update the system BIOS ROM while running Microsoft Windows NT,
    Windows 2000 and Windows Server 2003.  This capability allows the
    system ROM to be updated quickly and seamlessly, with little or
    no user interaction.  This component also provides the ability
    to perform remote ROM updates when used in conjunction with the
    Remote Deployment Console Utility.

2.  USAGE INSTRUCTIONS (INTERACTIVE)

    This procedure describes the steps necessary to update the system
    ROM interactively.

     1. Run the CPQSETUP.EXE installation program.

     2. The date of the current system ROM and the ROM available for
        update will be displayed.

     3. Click on the 'Install' button.  The system ROM will be updated
        with the new version.

     4. When the update completes, click on the 'Reboot' button to
        restart the system so that the new ROM will become effective.

3. ALTERNATIVE USAGE SCENARIOS

   This procedure describes the steps necessary to update the system
   ROM using CPQSETUP in a non-interactive (silent) mode.

   1. Run the CPQSETUP.EXE installation program with the following syntax:
      "cpqsetup.exe /s /r"

      /s is for silent operation
      /r is to specify a reboot after the update is complete
      /f is optional for forcing an update to occur even if the
         component is already up-to-date, or the current ROM
         version is newer than the available ROM version (i.e.
         downgrading to a previous version)

   2. The system ROM will be updated with no user interaction and the
      system will reboot to allow the new ROM revision to be effective.

4. NOTES

   1. On systems without redundant ROM, the current ROM image is backed
      up to the following location on the same drive the OS is installed:
      \cpqsystem\fwbackup\system.

   2. To see the results of the ROM update, you may view the contents of
      the log file located in \cpqsystem\log.

   3. The Remote Deployment Console Utility (SETUPC.EXE) can be used with
      the Online ROM Flash Component to allow you to remotely deploy a ROM
      update.  SETUPC.EXE can be retrieved from the ProLiant Support Paq
      for Windows NT/2000/2003 on the Compaq.com web site
      (http://www.compaq.com/support/files/server/us/index.html).
        
--------------------------------------------------------------------------
Copyright 2000-2004 by Hewlett-Packard Development Company, L.P.
All rights reserved.

Product names mentioned herein may be trademarks and/or registered
trademarks of their respective companies.
