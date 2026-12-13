/**
 * AirCheck 録音一覧（Google スプレッドシート用 Google Apps Script）
 *
 * 【導入手順（初回のみ）】
 * 1. Google Drive 上の「AirCheck_録音一覧」スプレッドシートを開く
 * 2. 上部メニュー「拡張機能」→「Apps Script」を開く
 * 3. エディタにこのファイルの内容をすべて貼り付けて保存（⌘S / Ctrl+S）
 * 4. スプレッドシートを再読み込みすると、メニューに「AirCheck」が追加されます
 *
 * 【ボタンを先頭シートに配置する場合（任意）】
 * 1. 先頭シート「一覧（すべて）」で「挿入」→「図形描画」からボタンを作成し G1 付近に配置
 * 2. 図形右上の「⋮」→「スクリプトを割り当て」に `rebuildCatalog` と入力
 *
 * 実行すると、このスプレッドシートが置かれている Google Drive フォルダ配下（サブフォルダ含む）
 * の .m4a / .mp3 ファイルを走査し、「一覧（すべて）」とラジオ局ごとのシートを再構築します。
 */

const ALL_SHEET_NAME = '一覧（すべて）';
const UNCLASSIFIED_NAME = '未分類';
const HEADERS = ['放送日時', 'ラジオ局', '番組名', 'ファイル名', '長さ', 'サイズ'];
const MIN_COLUMN_WIDTHS_PX = [160, 140, 260, 290, 96, 112];
const FILENAME_RE = /^\[([^\]]+)\](.+)_(\d{14})(?:_\d+)?$/;
const LEGACY_FILENAME_RE = /^\[([^\]]+)\]_(\d{14})_(.+)$/;
const SHEET_INVALID_RE = /[\[\]:*?/\\]+/g;
const FORMULA_PREFIX_RE = /^[=+\-@\t\r]/;
const MAX_PROBE_RUNTIME_MS = 270 * 1000; // GAS 6分制限に余裕を持たせて4.5分で再生時間取得を打ち切る
const MAX_FULL_BODY_BYTES = 262144; // Range 無視の HTTP 200 で許容する最大サイズ (256KB)
const PROBE_DELAY_MS = 100;
const PROBE_MAX_RETRIES = 3;

/**
 * スプレッドシート起動時にカスタムメニューを追加する。
 */
function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu('AirCheck')
    .addItem('フォルダから一覧を再構築', 'rebuildCatalog')
    .addToUi();
}

/**
 * このスプレッドシートの親フォルダ配下を走査し、録音一覧シートを再構築する。
 */
function rebuildCatalog() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const ui = SpreadsheetApp.getUi();

  try {
    const ssFile = DriveApp.getFileById(ss.getId());
    const parents = ssFile.getParents();
    if (!parents.hasNext()) {
      ui.alert('AirCheck', 'このスプレッドシートの親フォルダが見つかりませんでした。', ui.ButtonSet.OK);
      return;
    }
    const rootFolder = parents.next();
    const allSheet = ss.getSheets()[0];

    const probeCtx = {
      token: ScriptApp.getOAuthToken(),
      deadlineMs: Date.now() + MAX_PROBE_RUNTIME_MS,
      durationCache: loadExistingDurationCache_(allSheet),
      requestCount: 0,
    };

    const entries = [];
    scanFolderRecursive_(rootFolder, '', entries, 0);
    const filenameCounts = new Map();
    for (const entry of entries) {
      filenameCounts.set(entry.fileName, (filenameCounts.get(entry.fileName) || 0) + 1);
    }
    for (const entry of entries) {
      const lower = entry.fileName.toLowerCase();
      let durationStr = filenameCounts.get(entry.fileName) === 1
        ? (probeCtx.durationCache.get(entry.fileName) || '')
        : '';
      if (!durationStr && lower.endsWith('.m4a')) {
        durationStr = formatDurationSec_(
          readDriveMp4DurationSec_(entry.fileId, entry.sizeBytes, probeCtx)
        );
      }
      entry.duration = durationStr;
    }
    sortEntriesDesc_(entries);

    const usedNames = new Set();
    const allName = sanitizeSheetName_(ALL_SHEET_NAME, usedNames);
    if (allSheet.getName() !== allName) {
      allSheet.setName(allName);
    }

    // 先頭シートは削除せず（配置した図形ボタンを保持するため）、2枚目以降のシートを削除する
    const existingSheets = ss.getSheets();
    for (let i = existingSheets.length - 1; i >= 1; i--) {
      ss.deleteSheet(existingSheets[i]);
    }

    populateSheet_(allSheet, entries, true);

    // ラジオ局ごとにグルーピングして昇順でシート作成
    const grouped = new Map();
    for (const entry of entries) {
      if (!grouped.has(entry.station)) {
        grouped.set(entry.station, []);
      }
      grouped.get(entry.station).push(entry);
    }

    const stationNames = Array.from(grouped.keys()).sort();
    for (const stationName of stationNames) {
      const sheetTitle = sanitizeSheetName_(stationName, usedNames);
      const ws = ss.insertSheet(sheetTitle);
      populateSheet_(ws, grouped.get(stationName), false);
    }

    ss.setActiveSheet(allSheet);
    SpreadsheetApp.flush();

    ui.alert(
      'AirCheck',
      `録音一覧を再構築しました（計 ${entries.length} 件 / ${stationNames.length} 局）。`,
      ui.ButtonSet.OK
    );
  } catch (err) {
    console.error('rebuildCatalog failed:', err);
    ui.alert(
      'AirCheck',
      `録音一覧の再構築に失敗しました: ${err && err.message ? err.message : String(err)}`,
      ui.ButtonSet.OK
    );
  }
}

/**
 * 既存の先頭シートから「ファイル名 → 長さ」マップを読み込み、不要な Drive API 呼び出しを削減する。
 */
function loadExistingDurationCache_(sheet) {
  const cache = new Map();
  const ambiguous = new Set();
  try {
    const lastRow = sheet.getLastRow();
    const lastCol = sheet.getLastColumn();
    if (lastRow < 2 || lastCol < 5) {
      return cache;
    }
    const values = sheet.getRange(2, 4, lastRow - 1, 2).getDisplayValues();
    for (const row of values) {
      const fname = String(row[0] || '').trim();
      const dur = String(row[1] || '').trim();
      if (fname && /^\d{2,}:\d{2}:\d{2}$/.test(dur)) {
        if (cache.has(fname)) {
          cache.delete(fname);
          ambiguous.add(fname);
        } else if (!ambiguous.has(fname)) {
          cache.set(fname, dur);
        }
      }
    }
  } catch (err) {
    console.warn('既存キャッシュの読み込みに失敗しました:', err);
  }
  return cache;
}

/**
 * Google Drive フォルダを再帰走査して .m4a / .mp3 ファイルを収集する。
 */
function scanFolderRecursive_(folder, relPrefix, outEntries, depth) {
  if (depth > 10) {
    return;
  }
  const files = folder.getFiles();
  while (files.hasNext()) {
    const file = files.next();
    const name = file.getName();
    const lower = name.toLowerCase();
    if (!lower.endsWith('.m4a') && !lower.endsWith('.mp3')) {
      continue;
    }
    const relPath = relPrefix ? `${relPrefix}/${name}` : name;
    const sizeBytes = file.getSize();
    const entry = parseRecordingEntry_(relPath, name, sizeBytes, file.getLastUpdated(), '');
    entry.fileId = file.getId();
    entry.sizeBytes = sizeBytes;
    outEntries.push(entry);
  }

  const subFolders = folder.getFolders();
  while (subFolders.hasNext()) {
    const sub = subFolders.next();
    const subName = sub.getName();
    if (subName.startsWith('.')) {
      continue;
    }
    const childPrefix = relPrefix ? `${relPrefix}/${subName}` : subName;
    scanFolderRecursive_(sub, childPrefix, outEntries, depth + 1);
  }
}

/**
 * 相対パスとメタデータから 1 行分の録音情報を抽出する。
 */
function parseRecordingEntry_(relPath, fileName, sizeBytes, fallbackDate, durationStr) {
  const dotIdx = fileName.lastIndexOf('.');
  const stem = dotIdx > 0 ? fileName.slice(0, dotIdx) : fileName;

  const parts = relPath.split('/');
  let station = parts.length >= 2 ? parts.slice(0, -1).join(' ') : '';
  let title = stem;
  let recordedAt = '';

  const m = FILENAME_RE.exec(stem);
  if (m) {
    if (!station || parts.length >= 3) {
      station = m[1];
    }
    title = m[2];
    recordedAt = formatTimestamp14_(m[3]);
  } else {
    const legacy = LEGACY_FILENAME_RE.exec(stem);
    if (legacy) {
      if (!station || parts.length >= 3) {
        station = legacy[1];
      }
      title = legacy[3];
      recordedAt = formatTimestamp14_(legacy[2]);
    }
  }

  if (!recordedAt && fallbackDate instanceof Date) {
    recordedAt = Utilities.formatDate(fallbackDate, 'Asia/Tokyo', 'yyyy-MM-dd HH:mm:ss');
  }
  if (!station) {
    station = UNCLASSIFIED_NAME;
  }

  const sizeMb = Math.round((Math.max(0, Number(sizeBytes) || 0) / (1024 * 1024)) * 100) / 100;
  return {
    recordedAt,
    station,
    title,
    fileName,
    duration: typeof durationStr === 'string' ? durationStr : formatDurationSec_(durationStr),
    sizeMb,
  };
}

/**
 * 秒数を HH:MM:SS 形式へ整形する（不明時は空文字）。
 */
function formatDurationSec_(sec) {
  if (!sec || sec <= 0) {
    return '';
  }
  const total = Math.round(sec);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

/**
 * Google Drive の Range リクエストで先頭・末尾 64KB だけ取得し、MP4/M4A の再生時間（秒）を抽出する。
 */
function readDriveMp4DurationSec_(fileId, fileSize, probeCtx) {
  if (!fileSize || fileSize < 16) {
    return 0;
  }
  if (Date.now() > probeCtx.deadlineMs) {
    return 0;
  }
  const chunk = 65536;
  const url = `https://www.googleapis.com/drive/v3/files/${encodeURIComponent(fileId)}?alt=media`;
  const ranges = [`bytes=0-${Math.min(chunk - 1, fileSize - 1)}`];
  if (fileSize > chunk) {
    ranges.push(`bytes=${fileSize - chunk}-${fileSize - 1}`);
  }

  for (const rangeHeader of ranges) {
    if (Date.now() > probeCtx.deadlineMs) {
      return 0;
    }
    if (probeCtx.requestCount > 0) {
      Utilities.sleep(PROBE_DELAY_MS);
    }
    probeCtx.requestCount++;

    for (let attempt = 0; attempt <= PROBE_MAX_RETRIES; attempt++) {
      try {
        const resp = UrlFetchApp.fetch(url, {
          headers: {
            Authorization: `Bearer ${probeCtx.token}`,
            Range: rangeHeader,
          },
          muteHttpExceptions: true,
        });
        const code = resp.getResponseCode();
        if (code === 429 || (code >= 500 && code < 600)) {
          if (attempt < PROBE_MAX_RETRIES) {
            const hdrs = resp.getHeaders() || {};
            const retryAfter = Number(hdrs['Retry-After'] || hdrs['retry-after'] || 0);
            const waitMs = retryAfter > 0
              ? Math.min(retryAfter * 1000, 10000)
              : Math.min(500 * Math.pow(2, attempt), 8000);
            Utilities.sleep(waitMs);
            continue;
          }
          console.warn(`Drive Range リクエストがリトライ後も失敗しました (HTTP ${code}): ${fileId}`);
          return 0;
        }
        if (code === 206) {
          const bytes = resp.getContent();
          const dur = parseMp4DurationBytes_(bytes);
          if (dur > 0) {
            return dur;
          }
          break;
        }
        if (code === 200) {
          const hdrs = resp.getHeaders() || {};
          const contentLen = Number(hdrs['Content-Length'] || hdrs['content-length'] || fileSize);
          if (contentLen > MAX_FULL_BODY_BYTES) {
            console.warn(`Range 非対応の巨大応答をスキップしました (${contentLen} bytes): ${fileId}`);
            return 0;
          }
          const bytes = resp.getContent();
          const dur = parseMp4DurationBytes_(bytes);
          return dur > 0 ? dur : 0;
        }
        console.warn(`Drive Range リクエストが失敗しました (HTTP ${code}): ${fileId}`);
        return 0;
      } catch (err) {
        console.warn(`Drive Range リクエストで例外が発生しました (${fileId}):`, err);
        return 0;
      }
    }
  }
  return 0;
}

/**
 * バイト配列から MP4 mvhd ボックスを探して再生時間（秒）を返す。
 */
function parseMp4DurationBytes_(bytes) {
  if (!bytes || bytes.length < 28) {
    return 0;
  }
  const u8 = (i) => bytes[i] & 0xff;
  const u32 = (i) =>
    u8(i) * 16777216 + u8(i + 1) * 65536 + u8(i + 2) * 256 + u8(i + 3);

  for (let pos = 4; pos <= bytes.length - 24; pos++) {
    if (u8(pos) === 0x6d && u8(pos + 1) === 0x76 && u8(pos + 2) === 0x68 && u8(pos + 3) === 0x64) {
      const boxSize = u32(pos - 4);
      const p = pos + 4;
      if (boxSize >= 28 && p + 20 <= bytes.length) {
        const ver = u8(p);
        if (ver === 0) {
          const ts = u32(p + 12);
          const dur = u32(p + 16);
          if (ts > 0 && dur > 0) {
            return dur / ts;
          }
        } else if (ver === 1 && p + 32 <= bytes.length) {
          const ts = u32(p + 20);
          const dur = u32(p + 24) * 4294967296 + u32(p + 28);
          if (ts > 0 && dur > 0) {
            return dur / ts;
          }
        }
      }
    }
  }
  return 0;
}

/**
 * 14 桁タイムスタンプ (YYYYMMDDHHMMSS) を "YYYY-MM-DD HH:MM:SS" へ変換する。
 */
function formatTimestamp14_(ts) {
  if (!/^\d{14}$/.test(ts)) {
    return '';
  }
  const y = Number(ts.slice(0, 4));
  const mo = Number(ts.slice(4, 6));
  const d = Number(ts.slice(6, 8));
  const hh = Number(ts.slice(8, 10));
  const mm = Number(ts.slice(10, 12));
  const ss = Number(ts.slice(12, 14));
  if (y < 1900 || mo < 1 || mo > 12 || d < 1 || d > 31 || hh > 23 || mm > 59 || ss > 59) {
    return '';
  }
  return `${ts.slice(0, 4)}-${ts.slice(4, 6)}-${ts.slice(6, 8)} ${ts.slice(8, 10)}:${ts.slice(10, 12)}:${ts.slice(12, 14)}`;
}

/**
 * 録音日時の新しい順（降順）、同一日時はファイル名降順でソートする。
 */
function sortEntriesDesc_(entries) {
  entries.sort((a, b) => {
    if (a.recordedAt !== b.recordedAt) {
      return a.recordedAt < b.recordedAt ? 1 : -1;
    }
    if (a.fileName !== b.fileName) {
      return a.fileName < b.fileName ? 1 : -1;
    }
    return 0;
  });
}

/**
 * シート名制約（禁止文字・31文字上限・重複不可）に適合する名前を返す。
 */
function sanitizeSheetName_(rawName, usedNames) {
  let cleaned = String(rawName || '')
    .trim()
    .replace(SHEET_INVALID_RE, '_')
    .replace(/^'+|'+$/g, '');
  if (!cleaned) {
    cleaned = UNCLASSIFIED_NAME;
  }
  const base = cleaned.slice(0, 31);
  let candidate = base;
  let counter = 2;
  while (usedNames.has(candidate.toLowerCase())) {
    const suffix = `_${counter}`;
    candidate = `${base.slice(0, 31 - suffix.length)}${suffix}`;
    counter++;
  }
  usedNames.add(candidate.toLowerCase());
  return candidate;
}

/**
 * スプレッドシートの数式インジェクションを防ぐため先頭記号を無害化する。
 */
function sanitizeCellText_(val) {
  const text = String(val == null ? '' : val);
  return FORMULA_PREFIX_RE.test(text) ? `'${text}` : text;
}

/**
 * ワークシートにヘッダ・データ・書式・フィルタ・列幅を書き込む。
 */
function populateSheet_(sheet, entries, isFirstSheet) {
  const existingFilter = sheet.getFilter();
  if (existingFilter) {
    existingFilter.remove();
  }
  sheet.clearContents();
  sheet.clearFormats();

  const rows = [HEADERS];
  for (const e of entries) {
    rows.push([
      sanitizeCellText_(e.recordedAt),
      sanitizeCellText_(e.station),
      sanitizeCellText_(e.title),
      sanitizeCellText_(e.fileName),
      sanitizeCellText_(e.duration),
      e.sizeMb,
    ]);
  }

  sheet.getRange(1, 1, rows.length, HEADERS.length).setValues(rows);
  if (entries.length > 0) {
    sheet.getRange(2, 6, entries.length, 1).setNumberFormat('#,##0.00" MB"');
  }

  const headerRange = sheet.getRange(1, 1, 1, HEADERS.length);
  headerRange
    .setFontWeight('bold')
    .setFontColor('#1F2937')
    .setBackground('#DCE8F7')
    .setVerticalAlignment('middle');

  if (isFirstSheet) {
    sheet.setRowHeight(1, 32);
  }

  sheet.setFrozenRows(1);
  sheet.getRange(1, 1, rows.length, HEADERS.length).createFilter();

  for (let col = 1; col <= HEADERS.length; col++) {
    sheet.autoResizeColumn(col);
    const currentW = sheet.getColumnWidth(col);
    const minW = MIN_COLUMN_WIDTHS_PX[col - 1];
    sheet.setColumnWidth(col, Math.min(Math.max(currentW + 16, minW), 520));
  }
}
