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

  const ssFile = DriveApp.getFileById(ss.getId());
  const parents = ssFile.getParents();
  if (!parents.hasNext()) {
    ui.alert('AirCheck', 'このスプレッドシートの親フォルダが見つかりませんでした。', ui.ButtonSet.OK);
    return;
  }
  const rootFolder = parents.next();

  const entries = [];
  scanFolderRecursive_(rootFolder, '', entries);
  sortEntriesDesc_(entries);

  const usedNames = new Set();
  const allSheet = ss.getSheets()[0];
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
}

/**
 * Google Drive フォルダを再帰走査して .m4a / .mp3 ファイルを収集する。
 */
function scanFolderRecursive_(folder, relPrefix, outEntries) {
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
    const durationSec = lower.endsWith('.m4a')
      ? readDriveMp4DurationSec_(file.getId(), sizeBytes)
      : 0;
    outEntries.push(
      parseRecordingEntry_(relPath, name, sizeBytes, file.getLastUpdated(), durationSec)
    );
  }

  const subFolders = folder.getFolders();
  while (subFolders.hasNext()) {
    const sub = subFolders.next();
    const subName = sub.getName();
    if (subName.startsWith('.')) {
      continue;
    }
    const childPrefix = relPrefix ? `${relPrefix}/${subName}` : subName;
    scanFolderRecursive_(sub, childPrefix, outEntries);
  }
}

/**
 * 相対パスとメタデータから 1 行分の録音情報を抽出する。
 */
function parseRecordingEntry_(relPath, fileName, sizeBytes, fallbackDate, durationSec) {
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
    duration: formatDurationSec_(durationSec),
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
function readDriveMp4DurationSec_(fileId, fileSize) {
  const chunk = 65536;
  const token = ScriptApp.getOAuthToken();
  const url = `https://www.googleapis.com/drive/v3/files/${encodeURIComponent(fileId)}?alt=media`;
  const ranges = [`bytes=0-${Math.min(chunk - 1, Math.max(0, fileSize - 1))}`];
  if (fileSize > chunk) {
    ranges.push(`bytes=${fileSize - chunk}-${fileSize - 1}`);
  }

  for (const rangeHeader of ranges) {
    try {
      const resp = UrlFetchApp.fetch(url, {
        headers: {
          Authorization: `Bearer ${token}`,
          Range: rangeHeader,
        },
        muteHttpExceptions: true,
      });
      const code = resp.getResponseCode();
      if (code === 200 || code === 206) {
        const bytes = resp.getContent();
        const dur = parseMp4DurationBytes_(bytes);
        if (dur > 0) {
          return dur;
        }
      }
    } catch (_err) {
      return 0;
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
      e.recordedAt,
      e.station,
      e.title,
      e.fileName,
      e.duration,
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
