// The CSV and Excel downloads, made in the browser (the published copy has no server to make them). Same columns
// and order as /api/orders.csv and /api/orders.xlsx (govorders.api.app.orders_csv, insights.orders_workbook).
import type { Filters, Rec } from "./server";

const CRORE = 10 ** 7;
const cr = (v: number | null) => (v === null || v === undefined ? null : Number((v / CRORE).toFixed(4)));

// -- CSV (Python's csv module: minimal quoting, \r\n line ends, True/False, floats as repr) --------------------
const FLOAT_COLS = new Set(["govt_pct", "value_cr_min", "value_cr_max"]);
function csvCell(v: unknown, col: string): string {
  if (v === null || v === undefined) return "";
  let s: string;
  if (typeof v === "boolean") s = v ? "True" : "False";
  else if (typeof v === "number") s = FLOAT_COLS.has(col) && Number.isInteger(v) ? `${v}.0` : String(v);
  else s = String(v);
  return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

export function ordersCsv(rows: { e: Rec; section: string }[]): string {
  const cols = ["key", "ist_date", "company_name", "section", "awarder_name", "awarder_descriptor", "ownership",
    "subclass", "govt_pct", "stage", "value_basis", "currency", "amount", "value_cr_min", "value_cr_max",
    "gst", "on_bse", "on_nse", "headline"];
  const lines = [cols.join(",")];
  for (const { e, section } of rows) {
    const vals: Record<string, unknown> = {
      ...e, section, value_cr_min: cr(e.value_inr_min), value_cr_max: cr(e.value_inr_max),
    };
    lines.push(cols.map((c) => csvCell(vals[c], c)).join(","));
  }
  return `${lines.join("\r\n")}\r\n`;
}

// -- XLSX: a minimal workbook (stored zip, inline strings) ---------------------------------------------------------
type Cell = string | number | boolean | null | undefined | { date: string };

function colName(i: number): string {
  let s = "";
  for (let n = i + 1; n > 0; n = Math.floor((n - 1) / 26)) s = String.fromCharCode(65 + ((n - 1) % 26)) + s;
  return s;
}
const xml = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;")
  // characters XML 1.0 does not allow
  // eslint-disable-next-line no-control-regex
  .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, "");
const serial = (iso: string) => Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10)) / 86_400_000 + 25569;

function sheetXml(rows: Cell[][], opts: { widths?: number[]; boldFirst?: boolean; freeze?: boolean }): string {
  const out: string[] = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'];
  if (opts.freeze) out.push('<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>');
  if (opts.widths?.length) out.push(`<cols>${opts.widths.map((w, i) => `<col min="${i + 1}" max="${i + 1}" width="${w}" customWidth="1"/>`).join("")}</cols>`);
  out.push("<sheetData>");
  rows.forEach((row, r) => {
    const cells = row.map((v, c) => {
      const ref = `${colName(c)}${r + 1}`;
      const bold = opts.boldFirst && r === 0 ? ' s="1"' : "";
      if (v === null || v === undefined || v === "") return "";
      if (typeof v === "boolean") return `<c r="${ref}" t="b"${bold}><v>${v ? 1 : 0}</v></c>`;
      if (typeof v === "number") return `<c r="${ref}"${bold}><v>${v}</v></c>`;
      if (typeof v === "object") return `<c r="${ref}" s="2"><v>${serial(v.date)}</v></c>`;
      return `<c r="${ref}" t="inlineStr"${bold}><is><t xml:space="preserve">${xml(v)}</t></is></c>`;
    }).join("");
    out.push(`<row r="${r + 1}">${cells}</row>`);
  });
  out.push("</sheetData></worksheet>");
  return out.join("");
}

const CRC_TABLE = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    t[n] = c >>> 0;
  }
  return t;
})();
function crc32(b: Uint8Array): number {
  let c = 0xffffffff;
  for (let i = 0; i < b.length; i++) c = CRC_TABLE[(c ^ b[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

/** A zip archive with the files stored (no compression): what an .xlsx is. */
function zip(files: [string, string][]): Uint8Array {
  const enc = new TextEncoder();
  const parts: Uint8Array[] = [];
  const central: Uint8Array[] = [];
  let offset = 0;
  for (const [name, text] of files) {
    const data = enc.encode(text);
    const nameB = enc.encode(name);
    const crc = crc32(data);
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true);
    local.setUint16(4, 20, true);
    local.setUint16(6, 0x0800, true); // UTF-8 names
    local.setUint16(8, 0, true);
    local.setUint32(14, crc, true);
    local.setUint32(18, data.length, true);
    local.setUint32(22, data.length, true);
    local.setUint16(26, nameB.length, true);
    parts.push(new Uint8Array(local.buffer), nameB, data);
    const cen = new DataView(new ArrayBuffer(46));
    cen.setUint32(0, 0x02014b50, true);
    cen.setUint16(4, 20, true);
    cen.setUint16(6, 20, true);
    cen.setUint16(8, 0x0800, true);
    cen.setUint32(16, crc, true);
    cen.setUint32(20, data.length, true);
    cen.setUint32(24, data.length, true);
    cen.setUint16(28, nameB.length, true);
    cen.setUint32(42, offset, true);
    central.push(new Uint8Array(cen.buffer), nameB);
    offset += 30 + nameB.length + data.length;
  }
  const cenSize = central.reduce((a, b) => a + b.length, 0);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, files.length, true);
  end.setUint16(10, files.length, true);
  end.setUint32(12, cenSize, true);
  end.setUint32(16, offset, true);
  const all = [...parts, ...central, new Uint8Array(end.buffer)];
  const out = new Uint8Array(all.reduce((a, b) => a + b.length, 0));
  let p = 0;
  for (const a of all) { out.set(a, p); p += a.length; }
  return out;
}

function pyRepr(v: unknown): string {
  if (v === true) return "True";
  if (v === false) return "False";
  if (v === null || v === undefined) return "None";
  if (typeof v === "number") return Number.isInteger(v) ? `${v}.0` : String(v);
  if (Array.isArray(v)) return `[${v.map(pyRepr).join(", ")}]`;
  return `'${String(v)}'`;
}

export function ordersXlsx(rows: { e: Rec; section: string }[], f: Filters, sectorLabels: Record<string, string>): Uint8Array {
  const head = ["Date (IST)", "Company", "Section", "Awarder", "Awarder (undisclosed)", "Ownership", "Subclass",
    "Govt %", "Stage", "Counts as inflow", "Value basis", "Currency", "Amount (stated)",
    "Value ₹ Cr (min)", "Value ₹ Cr (max)", "GST", "Sector", "Materiality % of mcap",
    "AR T0", "CAR T0..T+5", "On BSE", "On NSE", "XBRL", "Headline", "Event key"];
  const data: Cell[][] = [head];
  for (const { e, section } of rows.slice(0, 50_000)) {
    const m = e.market;
    data.push([{ date: e.ist_date }, e.company_name, section, e.awarder_name, e.awarder_descriptor, e.ownership,
      e.subclass, e.govt_pct, e.stage, Boolean(e.counts_as_inflow), e.value_basis, e.currency, e.amount,
      cr(e.value_inr_min), cr(e.value_inr_max), e.gst, e.sector ? sectorLabels[e.sector] ?? null : null,
      e.materiality_pct, m ? m.ar_t0 : null, m ? m.car_0_5 : null, Boolean(e.on_bse), Boolean(e.on_nse),
      Boolean(e.has_xbrl), e.headline, e.key]);
  }
  const widths = [11, 34, 13, 34, 24, 13, 16, 8, 12, 9, 11, 8, 16, 12, 12, 7, 22, 11, 8, 10, 7, 7, 7, 60, 18];
  const shown = Object.entries(f).filter(([, v]) => !(v === null || v === false || (Array.isArray(v) && !v.length)));
  const about: Cell[][] = [
    ["Disclosed orders filed on BSE and NSE, deduplicated into one row per order."],
    ["Values are as filed. Banded/range values give min and max; undisclosed values are blank."],
    [`Filters: {${shown.map(([k, v]) => `'${k}': ${pyRepr(v)}`).join(", ")}}`],
  ];
  return zip([
    ["[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>'],
    ["_rels/.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>'],
    ["xl/workbook.xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Orders" sheetId="1" r:id="rId1"/><sheet name="About" sheetId="2" r:id="rId2"/></sheets></workbook>'],
    ["xl/_rels/workbook.xml.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/><Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>'],
    ["xl/styles.xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><numFmts count="1"><numFmt numFmtId="164" formatCode="yyyy-mm-dd"/></numFmts><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/><xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'],
    ["xl/worksheets/sheet1.xml", sheetXml(data, { widths, boldFirst: true, freeze: true })],
    ["xl/worksheets/sheet2.xml", sheetXml(about, {})],
  ]);
}
