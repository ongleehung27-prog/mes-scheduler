MES Scheduler - 工序排程模拟器
==============================
Put this whole folder anywhere on your PC (e.g. next to agent-office).

EVERY TIME (about 2 minutes)
  1. Double-click refresh.bat
  2. Paste the MES token when asked (Chrome > MES > F12 > Network > any request >
     Request Headers > "authorization:"). Never share the token with anyone.
  3. It creates mes_work_orders.csv and schedule_input.csv, and opens simulator.html.
  4. In the page, section 5 > choose schedule_input.csv.

FILES
  simulator.html     the simulator (works offline, double-click to open)
  mes_fetch.py       downloads work orders from the MES (read-only)
  mes_prepare.py     makes schedule_input.csv for the simulator
  refresh.bat        runs both steps
  tools/             summary/probe helpers, build_model.py (rebuilds model.json
                     from the MES process-step Excel export), logic source,
                     animated agent-office page

Needs Python 3 only (no extra packages for the daily steps).
Routes/equipment come from the Excel export (model.json inside simulator.html).
To refresh them: python tools\build_model.py "<excel file>" model.json, then ask Claude to rebuild the page.
