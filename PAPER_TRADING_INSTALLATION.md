# Installing Q Trading on Windows

Use this repository on a private Windows desktop with Python 3.13 x64 and
the Windows Python launcher. Keep the folder together, including src,
scripts, docs and results. Do not run as administrator. Do not place the
private data directory on a network share.

1. In Explorer open D:\github\Q_Trading. Double-click INSTALL.cmd.
   This creates %USERPROFILE%\.qtrading\venv-3f and installs the pinned
   wheels in requirements-paper.txt. It runs pip check and an import test.
   Internet access is required on first installation.
2. Open the existing MT5 terminal and check its connection manually. Do
   not enable automated trading. The default executable is
   C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe. For another
   installation set the Windows user environment variable QTRADING_TERMINAL
   to the executable path. Never store login data here.
3. Double-click START_PAPER_TRADING.cmd. Leave its console window open.
   The default browser opens http://127.0.0.1:8765/ after import and
   startup checks. Wait for the first complete poll. On the tested PC
   synchronization took over a minute. No account starts from installation
   or a first launch.
4. CHECK_SYSTEM.cmd reports current service status. STOP_PAPER_TRADING.cmd
   requests graceful shutdown. Wait for an in-progress poll to finish
   before restarting. Closing the browser alone leaves the console running.

All launchers use quoted paths. A second launch on the same directory or
port fails. Use the existing browser window. If the port is occupied by a
different application, close that application only if it is safe to do so.
For a failed install, check py -3.13 --version and package access. If Windows
blocks script execution, check the source before following local IT policy.

The private console directory is %USERPROFILE%\.qtrading\paper-console.
On this host the first launch uses a SQLite online snapshot of the private
3e-approved.sqlite when present. A blank installation cannot infer earlier
approvals. The private feed must be reviewed independently before use.
No private cache, database, terminal login or integration test history is
distributed with this repository.

## Optional startup

Nothing is registered automatically. If explicitly desired later, create
a shortcut to START_PAPER_TRADING.cmd in the current user's shell:startup
folder after testing manual startup. Remove the shortcut to undo. This
starts the console and may resume a previously authorized account. Leave
automatic startup disabled during review.
