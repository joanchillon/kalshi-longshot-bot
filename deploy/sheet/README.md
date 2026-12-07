# Kapp Google Sheet without IMPORTDATA

The Kapp sheet (Joan's dashboard) read four files from the public repo with `IMPORTDATA`:
`data/info_summary.csv`, `info_types.csv`, `info_daily.csv` and `picks_sheet.csv`. Those URLs stop working
when the repo is private. `kapp_sheet.gs` is an Apps Script that lives inside the sheet. Every hour it reads
the same four files through the GitHub API, using a read-only token, and writes them to tabs named
`gh_<file>`. The bot, the server and the repo are not changed; the sync keeps writing the four CSVs as today.

Only Joan does these steps. No agent touches the sheet or the token.

1. **Token (GitHub):** Settings > Developer settings > Fine-grained tokens > Generate new token.
   - Repository access: only `kalshi-longshot-bot`.
   - Permissions: **Contents: Read-only**, and nothing else.
   - Expiration: Joan's choice (1 year suggested). Put a calendar reminder to renew it.
   - Copy it straight into step 3. It never goes in a chat, a file or this code.
2. **Script (in the sheet):** Extensions > Apps Script. Replace the empty file with `kapp_sheet.gs` and save.
3. **Token in the script:** Project Settings (gear) > Script properties > Add property.
   - Name: `GH_TOKEN`
   - Value: the token
4. **Start it:** in the editor, choose `setupHourlyTrigger` and press Run. Accept Google's permission screen.
   It asks to see and edit this spreadsheet and to connect to an external service (GitHub).
   This first run fills the `gh_*` tabs and `gh_status`.
5. **Check, with the repo still public:** each `gh_<file>` tab must match what its `IMPORTDATA` cell shows,
   and `gh_status` must say `ok` four times.
6. **Switch the formulas (only after step 5):** replace each `=IMPORTDATA("…/data/<file>.csv")` cell with
   `=FILTER(gh_<file>!A:Z, LEN(gh_<file>!A:A))`. For example, `info_summary` becomes
   `=FILTER(gh_info_summary!A:Z, LEN(gh_info_summary!A:A))`. Charts and formulas that read those cells
   keep working.

## How it behaves
- **Refresh:** every hour, plus the menu **Kapp > Update now** for a refresh by hand.
- **When a download fails** (expired token, GitHub down): that tab keeps its previous data, and `gh_status`
  shows `ERROR (previous data kept)` with the time and the HTTP code. A 401 means the token expired or is wrong.
- **Values:** numbers are written as numbers. Text starting with `=`, `+`, `-` or `@` is kept as plain text, so a
  CSV cell can never become a formula.
- **Who can see the token:** anyone with *edit* access to the sheet can open the script's properties. Keep the
  sheet unshared for editing. With a read-only, one-repo token, the worst case is someone reading the repo.
- **Renewals:** add this token to Joan's renewal list, next to the Kalshi location check (every 7 days) and the
  `kapp-alert` token.
