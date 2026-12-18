import { createHash } from "node:crypto";
import { execFile } from "node:child_process";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { existsSync } from "node:fs";
import { promisify } from "node:util";

const FDA_EXPORT_URL =
  "https://www.accessdata.fda.gov/scripts/searchtobacco/";
const DATA_DIR = new URL("../data/", import.meta.url);
const CURRENT_FILE = new URL("current.json", DATA_DIR);
const CHANGES_FILE = new URL("changes.json", DATA_DIR);
const CSV_FILE = new URL("fda-tobacco-products.csv", DATA_DIR);
const execFileAsync = promisify(execFile);
const MAX_RECORD_DROP_RATIO = 0.15;

const fieldMap = {
  "Company": "company",
  "Product Name": "productName",
  "Category": "category",
  "Sub-Category": "subCategory",
  "Submission Type - Marketing Authority": "submissionType",
  "Date of Action": "actionDate",
  "Order Letter": "orderLetter",
  "Decision Summary": "decisionSummary",
  "Environmental Assessment": "environmentalAssessment",
  "FONSI": "fonsi",
  "STN": "stn",
  "Associated MRTP": "associatedMrtp",
  "Additional Information": "additionalInformation",
  "Additional Information Link": "additionalInformationLink"
};

async function main() {
  await mkdir(DATA_DIR, { recursive: true });

  const old = await readJsonIfExists(CURRENT_FILE);
  const previous = old?.sourceMethod === "category-search-v1" ? old : null;
  const { stdout } = await execFileAsync("python3", [new URL("./search.py", import.meta.url).pathname], { maxBuffer: 64 * 1024 * 1024 });
  const { rows, asOf, csvText, expected } = JSON.parse(stdout);
  const records = rows.map(normalizeRecord).filter(Boolean);

  if (!records.length || records.length !== expected) throw new Error("FDA search count mismatch");
  if (previous?.totalRecords && records.length < previous.totalRecords * (1 - MAX_RECORD_DROP_RATIO)) {
    throw new Error(
      `FDA export returned ${records.length.toLocaleString()} records, down from ${previous.totalRecords.toLocaleString()}. ` +
        "Refusing to overwrite the snapshot because this looks like a partial export."
    );
  }

  const previousIds = new Set((previous?.records ?? []).map((record) => record.id));
  const newRecords = previous ? records.filter((record) => !previousIds.has(record.id)) : [];
  const generatedAt = new Date().toISOString();

  const current = {
    sourceMethod: "category-search-v1",
    source: FDA_EXPORT_URL,
    sourcePage: "https://www.accessdata.fda.gov/scripts/searchtobacco/",
    asOf,
    generatedAt,
    totalRecords: records.length,
    records
  };

  const changes = {
    source: FDA_EXPORT_URL,
    sourcePage: current.sourcePage,
    asOf,
    generatedAt,
    firstRun: !previous,
    previousAsOf: previous?.asOf ?? null,
    previousTotalRecords: previous?.totalRecords ?? 0,
    currentTotalRecords: records.length,
    newRecordCount: newRecords.length,
    newRecords
  };

  await writeFile(CSV_FILE, csvText, "utf8");
  await writeJson(CURRENT_FILE, current);
  await writeJson(CHANGES_FILE, changes);

  console.log(
    `Wrote ${records.length.toLocaleString()} FDA tobacco product records (${newRecords.length.toLocaleString()} new).`
  );
}

function normalizeRecord(row) {
  const record = {};
  for (const [sourceKey, targetKey] of Object.entries(fieldMap)) {
    record[targetKey] = cleanCell(row[sourceKey] ?? "");
  }

  if (!record.company && !record.productName && !record.stn) {
    return null;
  }

  record.actionDateIso = toIsoDate(record.actionDate);
  record.id = createHash("sha256")
    .update(
      [
        record.company,
        record.productName,
        record.category,
        record.subCategory,
        record.submissionType,
        record.actionDate,
        record.stn
      ].join("|")
    )
    .digest("hex")
    .slice(0, 16);

  return record;
}

function cleanCell(value) {
  return value
    .replace(/<br\s*\/?>/gi, " ")
    .replace(/<[^>]*>/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function toIsoDate(value) {
  const match = value.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
  if (!match) return "";
  const [, month, day, year] = match;
  return `${year}-${month.padStart(2, "0")}-${day.padStart(2, "0")}`;
}

async function readJsonIfExists(fileUrl) {
  if (!existsSync(fileUrl)) return null;
  return JSON.parse(await readFile(fileUrl, "utf8"));
}

async function writeJson(fileUrl, value) {
  await writeFile(fileUrl, `${JSON.stringify(value, null, 2)}\n`, "utf8");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
