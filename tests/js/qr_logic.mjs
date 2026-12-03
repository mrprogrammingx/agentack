// Checks of app/ui/qr.js, the QR code encoder of /build's live site card, in plain Node
// (no npm packages):
//
//   node tests/js/qr_logic.mjs app/ui/qr.js
//
// Every code is read back from the SVG qr.js makes by tests/js/qr_decode.mjs, a reader
// written apart from the encoder, and two are compared module by module with fixed
// vectors (tests/js/qr_vectors.json; the same codes, drawn on /build, were read by
// Chrome's own QR reader, BarcodeDetector). Prints one PASS or FAIL line per check and a
// summary line, and exits 1 on any failure. tests/test_build_logic.py runs it under pytest.
import fs from "node:fs";
import vm from "node:vm";
import { CAPACITY_M, decode, readSvg } from "./qr_decode.mjs";

const SCRIPT = fs.readFileSync(process.argv[2], "utf8");
const VECTORS = JSON.parse(fs.readFileSync(new URL("./qr_vectors.json", import.meta.url), "utf8"));

let passed = 0;
let failed = 0;
function check(label, ok, detail) {
  if (ok) {
    passed++;
    console.log("PASS  " + label);
  } else {
    failed++;
    console.log("FAIL  " + label + (detail === undefined ? "" : "  -- " + JSON.stringify(detail)));
  }
}

const context = { window: {} };
vm.runInNewContext(SCRIPT, context);
const QR = context.window.AgentackQR;

function roundTrip(text) {
  const qr = QR.encode(text);
  const { quiet, grid } = readSvg(QR.svg(qr));
  return { qr, quiet, grid, read: decode(grid) };
}

function rows(qr) {
  const out = [];
  for (let y = 0; y < qr.size; y++) {
    let row = "";
    for (let x = 0; x < qr.size; x++) row += qr.dark(x, y) ? "1" : "0";
    out.push(row);
  }
  return out;
}

check("api: encode and svg only", Object.keys(QR).sort().join(",") === "encode,svg");

// Site addresses as /build shows them, and the edges of every version.
const addresses = [
  "https://golden-crust-bakery.sites.example.com/",
  "https://sweet-lisbon.sites.example.com/",
  "http://padaria-sol.localhost:8001/",
  "https://" + "a".repeat(30) + ".sites.example.com/",
];
const errors = [];
for (const text of addresses) {
  try {
    const { read } = roundTrip(text);
    if (read.text !== text) errors.push([text, read.text]);
  } catch (err) {
    errors.push([text, String(err)]);
  }
}
check("decode: site addresses read back exactly", errors.length === 0, errors);

const sizes = [];
const wrong = [];
let seed = 7;
const random = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
for (let length = 1; length <= CAPACITY_M[10]; length++) {
  let text = "";
  for (let i = 0; i < length; i++) text += String.fromCharCode(33 + Math.floor(random() * 94));
  try {
    const { qr, read } = roundTrip(text);
    const smallest = CAPACITY_M.findIndex((c, v) => v > 0 && c >= length);
    if (read.text !== text || read.level !== "M" || qr.version !== smallest || read.version !== smallest) wrong.push(length);
    sizes.push(qr.version);
  } catch (err) {
    wrong.push([length, String(err)]);
  }
}
check("decode: every length from 1 to 213 bytes reads back, in the smallest version", wrong.length === 0, wrong.slice(0, 5));
check("versions: 1 to 10 are all used", new Set(sizes).size === 10);

const masks = new Set();
for (let i = 0; i < 60; i++) masks.add(roundTrip("https://site-" + i + ".sites.example.com/").read.mask);
check("masks: the lowest-penalty mask varies with the data (several seen)", masks.size >= 4, [...masks]);

{
  const { read } = roundTrip("https://café-ünïcode.example/ü€😀");
  check("decode: UTF-8 text reads back", read.text === "https://café-ünïcode.example/ü€😀", read.text);
}

check("level: error correction is M", addresses.every((t) => roundTrip(t).read.level === "M"));

{
  const svg = QR.svg(QR.encode(addresses[0]));
  const { quiet } = readSvg(svg);
  check("svg: a 4-module quiet zone, black modules on a white background, crisp edges",
    quiet === 4 && svg.includes('fill="#ffffff"') && svg.includes('fill="#000000"') && svg.includes('shape-rendering="crispEdges"'));
  check("svg: nothing but the modules (the text is not in it)", !svg.includes("example") && !/<(script|text|a|foreignObject)\b/.test(svg));
}

check("too long: more than 213 bytes gives null", QR.encode("x".repeat(214)) === null && QR.encode("x".repeat(213)) !== null);

{
  // The reader really checks: one flipped data module breaks the Reed-Solomon syndromes
  // (or the format), so a wrong code can't pass.
  const qr = QR.encode(addresses[0]);
  const { grid } = readSvg(QR.svg(qr));
  grid[qr.size - 1][qr.size - 1] = !grid[qr.size - 1][qr.size - 1];
  let threw = false;
  try {
    decode(grid);
  } catch (err) {
    threw = true;
  }
  check("reader: a damaged code is refused", threw);
}

for (const vector of VECTORS) {
  const qr = QR.encode(vector.text);
  check("vector: " + vector.text + " matches module by module",
    qr.version === vector.version && qr.mask === vector.mask && JSON.stringify(rows(qr)) === JSON.stringify(vector.rows));
}

check("source: no network, no storage, no eval", !/fetch\(|XMLHttpRequest|WebSocket|sendBeacon|import\(|localStorage|sessionStorage|eval\(|new Function|innerHTML/.test(SCRIPT));

console.log(passed + " of " + (passed + failed) + " checks passed");
process.exit(failed ? 1 : 0);
