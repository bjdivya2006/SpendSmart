SpendSmart – Student Finance Dashboard (Feature Upgrade)
==========================================================

This package contains the updated application files based on the files supplied.

New additions
-------------
1. Recurring expense tracker (monthly; user confirms payment before it is added).
2. Financial health score with a visible score breakdown.
3. Smart in-app alerts and optional browser notifications while the website is open.
4. CSV and XLSX expense import.
5. Responsive layouts for the added finance tools.

Existing functionality retained
-------------------------------
Login/register, email OTP password reset, dashboard, transactions, history,
analytics, income, savings goals, category budgets, bill reminders, 50/30/20
rule, daily spending limit, semester tracker, no-spend challenge, Gemini AI,
PDF and Excel reports.

IMPORTANT – protect your existing data
---------------------------------------
- Back up your current spendsmart.db before updating.
- Keep your existing .env file. It contains private settings and API credentials.
- Do NOT replace or delete your existing spendsmart.db.
- Do NOT copy .venv into this package.

Installation on Windows / VS Code
---------------------------------
1. Extract this ZIP into your existing SpendSmart project folder, allowing the
   updated app.py, templates and static files to replace the old versions.
2. Keep your existing .env and spendsmart.db in the project root.
3. Open the project folder in VS Code.
4. In PowerShell run:

   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   python app.py

5. Open http://127.0.0.1:5000 and sign in.
6. Hard-refresh the page with Ctrl+Shift+R.

Gemini configuration
--------------------
Keep your existing Gemini key in .env. The model setting should be:

GEMINI_MODEL=gemini-3.1-flash-lite

Never share your .env file or API key.

Expense import template
-----------------------
Use static/expense_import_template.csv as a sample. Required columns:
Date, Category, Amount
Optional columns: Note, Other Name

Supported file formats: .csv and .xlsx (Excel workbook's first worksheet).
Maximum upload size: 5 MB. Dates supported: YYYY-MM-DD, DD-MM-YYYY,
DD/MM/YYYY or MM/DD/YYYY.

Recurring expense behavior
--------------------------
Recurring entries are reminders/rules only. SpendSmart does not charge a card
or create expenses automatically. After paying a recurring bill, click
"Record this month". This adds one transaction and prevents a second recording
for that same recurring item in the same month.

Smart browser alerts
--------------------
In-app notifications appear in the Money tools section. Browser notifications
are optional and require the user to click "Enable browser alerts". They appear
while SpendSmart is open; this package does not install a background service
worker or send push notifications when the browser is closed.

Validation performed
--------------------
Python syntax compilation and JavaScript syntax checks were run on the updated
files. The package has not been run against your personal Windows environment
or your existing database here. Keep the backup and test your account after
updating.
