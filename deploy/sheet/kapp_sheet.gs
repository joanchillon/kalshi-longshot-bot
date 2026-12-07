/**
 * Kapp sheet: copies the bot's four summary CSVs from the repo into this spreadsheet, every hour.
 * Replaces the IMPORTDATA formulas, which stop working when the repo goes private.
 *
 * Setup (Joan, once; see deploy/sheet/README.md):
 *  1. Fine-grained GitHub token: only this repo, Contents read-only, nothing else.
 *  2. Extensions > Apps Script: paste this file. Project Settings > Script properties: add GH_TOKEN.
 *     The token is never written in this code.
 *  3. Run setupHourlyTrigger once and accept Google's permission screen.
 *
 * Each CSV goes to its own tab (gh_info_summary, gh_info_types, gh_info_daily, gh_picks_sheet).
 * If a download fails, that tab keeps its previous data and the gh_status tab records the error,
 * so the sheet is never left blank. Menu "Kapp > Update now" refreshes by hand.
 */

var REPO = 'joanchillon/kalshi-longshot-bot';
var FILES = ['info_summary', 'info_types', 'info_daily', 'picks_sheet'];
var TAB_PREFIX = 'gh_';
var STATUS_TAB = 'gh_status';

function onOpen() {
  SpreadsheetApp.getUi().createMenu('Kapp').addItem('Update now', 'refreshKapp').addToUi();
}

/** Downloads every file and writes the ones that arrived intact. Never clears a tab on failure. */
function refreshKapp() {
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(30 * 1000)) return;            // another refresh is running
  try {
    var token = PropertiesService.getScriptProperties().getProperty('GH_TOKEN');
    var ss = SpreadsheetApp.getActive();
    var status = [];
    FILES.forEach(function (name) {
      var now = new Date();
      try {
        if (!token) throw new Error('GH_TOKEN is not set in Script properties');
        var rows = fetchCsv_(name, token);
        writeTab_(ss, TAB_PREFIX + name, rows);
        status.push([name, 'ok', now, rows.length - 1, '']);
      } catch (e) {
        status.push([name, 'ERROR (previous data kept)', now, '', String(e.message || e).slice(0, 300)]);
      }
    });
    writeStatus_(ss, status);
  } finally {
    lock.releaseLock();
  }
}

/** One file from the GitHub contents API, as rows. Throws unless the answer is a complete CSV. */
function fetchCsv_(name, token) {
  var url = 'https://api.github.com/repos/' + REPO + '/contents/data/' + name + '.csv';
  var resp = UrlFetchApp.fetch(url, {
    headers: {
      Authorization: 'Bearer ' + token,
      Accept: 'application/vnd.github.raw',
      'X-GitHub-Api-Version': '2022-11-28'
    },
    muteHttpExceptions: true,
    followRedirects: true
  });
  var code = resp.getResponseCode();
  if (code !== 200) {
    var hint = code === 401 ? ' (token expired or wrong)' : code === 404 ? ' (no access to the file or repo)' : '';
    throw new Error('GitHub answered ' + code + hint);     // the token is never put in the message
  }
  var rows = Utilities.parseCsv(resp.getContentText('UTF-8'));
  if (!rows.length || rows[0].length < 2) throw new Error('empty or unreadable CSV');
  var width = rows[0].length;
  return rows.map(function (r) {
    var out = [];
    for (var i = 0; i < width; i++) out.push(cell_(i < r.length ? r[i] : ''));
    return out;
  });
}

/** Numbers become numbers; text that would be read as a formula is kept as plain text. */
function cell_(v) {
  if (/^-?\d+(\.\d+)?$/.test(v)) return Number(v);
  if (/^[=+\-@]/.test(v)) return "'" + v;     // Sheets also reads "-A1" as a formula; plain negatives were caught above
  return v;
}

/** Writes the new rows over the old ones first, then clears only what is left beyond them,
 *  so a failed write never leaves the tab blank. */
function writeTab_(ss, tabName, rows) {
  var sh = ss.getSheetByName(tabName) || ss.insertSheet(tabName);
  var n = rows.length, w = rows[0].length;
  sh.getRange(1, 1, n, w).setValues(rows);
  var lastRow = sh.getLastRow(), lastCol = sh.getLastColumn();
  if (lastRow > n) sh.getRange(n + 1, 1, lastRow - n, Math.max(lastCol, w)).clearContent();
  if (lastCol > w) sh.getRange(1, w + 1, n, lastCol - w).clearContent();
  SpreadsheetApp.flush();
}

function writeStatus_(ss, status) {
  var sh = ss.getSheetByName(STATUS_TAB) || ss.insertSheet(STATUS_TAB);
  var head = [['File', 'Result', 'Checked (sheet time)', 'Rows', 'Error']];
  sh.clearContents();
  sh.getRange(1, 1, 1, 5).setValues(head);
  sh.getRange(2, 1, status.length, 5).setValues(status);
}

/** Run once: one hourly refresh (removes older copies of the same trigger first). */
function setupHourlyTrigger() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'refreshKapp') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('refreshKapp').timeBased().everyHours(1).create();
  refreshKapp();
}
