// A QR code reader for the tests, written apart from app/ui/qr.js from the standard's
// tables (ISO/IEC 18004): it reads the SVG that qr.js makes back into modules, checks the
// quiet zone, the colours, the finder, timing and alignment patterns, the format and
// version information (BCH), unmasks, de-interleaves the blocks, checks every block's
// Reed-Solomon syndromes are zero, and parses the byte-mode text. Versions 1 to 10.

// The standard's table for level M: [blocks, data codewords per block] groups, and the
// error correction codewords per block.
const LEVEL_M = {
  1: { groups: [[1, 16]], ecc: 10 },
  2: { groups: [[1, 28]], ecc: 16 },
  3: { groups: [[1, 44]], ecc: 26 },
  4: { groups: [[2, 32]], ecc: 18 },
  5: { groups: [[2, 43]], ecc: 24 },
  6: { groups: [[4, 27]], ecc: 16 },
  7: { groups: [[4, 31]], ecc: 18 },
  8: { groups: [[2, 38], [2, 39]], ecc: 22 },
  9: { groups: [[3, 36], [2, 37]], ecc: 22 },
  10: { groups: [[4, 43], [1, 44]], ecc: 26 },
};
// Alignment pattern centres (the standard's Annex E).
const ALIGN = {
  1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34],
  7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50],
};
// Byte mode capacity at level M (the standard's Table 7).
export const CAPACITY_M = [0, 14, 26, 42, 62, 84, 106, 122, 152, 180, 213];
const LEVELS = ["M", "L", "H", "Q"]; // the format information's two bits, 00..11

// GF(256) by log and antilog tables (qr.js multiplies bit by bit instead).
const EXP = new Array(512);
const LOG = new Array(256);
{
  let x = 1;
  for (let i = 0; i < 255; i++) {
    EXP[i] = x;
    LOG[x] = i;
    x <<= 1;
    if (x & 0x100) x ^= 0x11d;
  }
  for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255];
}
const mul = (a, b) => (a === 0 || b === 0 ? 0 : EXP[LOG[a] + LOG[b]]);

function polyRemainder(value, valueBits, generator, generatorBits) {
  let rem = value << (generatorBits - 1);
  for (let bit = valueBits + generatorBits - 2; bit >= generatorBits - 1; bit--) {
    if ((rem >> bit) & 1) rem ^= generator << (bit - (generatorBits - 1));
  }
  return rem;
}

// Every valid 15-bit format word, by level and mask.
const FORMATS = [];
for (let level = 0; level < 4; level++) {
  for (let mask = 0; mask < 8; mask++) {
    const data = (level << 3) | mask;
    FORMATS.push({ level: LEVELS[level], mask, word: ((data << 10) | polyRemainder(data, 5, 0b10100110111, 11)) ^ 0b101010000010010 });
  }
}

const MASK = [
  (i, j) => (i + j) % 2 === 0,
  (i) => i % 2 === 0,
  (i, j) => j % 3 === 0,
  (i, j) => (i + j) % 3 === 0,
  (i, j) => (Math.floor(i / 2) + Math.floor(j / 3)) % 2 === 0,
  (i, j) => ((i * j) % 2) + ((i * j) % 3) === 0,
  (i, j) => (((i * j) % 2) + ((i * j) % 3)) % 2 === 0,
  (i, j) => (((i * j) % 3) + ((i + j) % 2)) % 2 === 0,
]; // i = row, j = column, as the standard writes them

// The SVG qr.js makes -> { grid (rows of booleans, quiet zone removed), quiet }.
export function readSvg(svg) {
  const view = /viewBox="0 0 (\d+) (\d+)"/.exec(svg);
  if (!view || view[1] !== view[2]) throw new Error("no square viewBox");
  const n = Number(view[1]);
  const rect = /<rect width="(\d+)" height="(\d+)" fill="#ffffff"\/>/.exec(svg);
  if (!rect || Number(rect[1]) !== n || Number(rect[2]) !== n) throw new Error("no white background over the whole code");
  const path = /<path d="([^"]*)" fill="#000000"\/>/.exec(svg);
  if (!path) throw new Error("no black modules");
  const full = Array.from({ length: n }, () => new Array(n).fill(false));
  const squares = path[1].match(/M\d+,\d+h1v1h-1z/g) || [];
  if (squares.join("") !== path[1]) throw new Error("unexpected path data");
  for (const sq of squares) {
    const [, x, y] = /M(\d+),(\d+)/.exec(sq);
    full[Number(y)][Number(x)] = true;
  }
  let lo = n;
  let hi = -1;
  full.forEach((row, y) => row.forEach((dark, x) => {
    if (dark) {
      lo = Math.min(lo, x, y);
      hi = Math.max(hi, x, y);
    }
  }));
  const quiet = Math.min(lo, n - 1 - hi);
  if (lo !== n - 1 - hi) throw new Error("the code is not centred");
  const size = n - 2 * quiet;
  return { quiet, grid: full.slice(quiet, quiet + size).map((row) => row.slice(quiet, quiet + size)) };
}

// Rows of booleans (dark = true) -> { text, version, level, mask }; throws on anything wrong.
export function decode(grid) {
  const size = grid.length;
  const version = (size - 17) / 4;
  if (!Number.isInteger(version) || version < 1 || version > 10) throw new Error("size " + size);
  const at = (row, col) => grid[row][col];
  const fn = Array.from({ length: size }, () => new Array(size).fill(false));
  const expect = (row, col, dark, what) => {
    if (at(row, col) !== dark) throw new Error(what + " wrong at " + row + "," + col);
    fn[row][col] = true;
  };
  // Finders and their separators
  for (const [r0, c0] of [[0, 0], [0, size - 7], [size - 7, 0]]) {
    for (let r = -1; r <= 7; r++) {
      for (let c = -1; c <= 7; c++) {
        const row = r0 + r;
        const col = c0 + c;
        if (row < 0 || col < 0 || row >= size || col >= size) continue;
        const ring = Math.max(Math.abs(r - 3), Math.abs(c - 3));
        expect(row, col, ring === 0 || ring === 1 || ring === 3, "finder");
      }
    }
  }
  // Timing
  for (let i = 8; i < size - 8; i++) {
    expect(6, i, i % 2 === 0, "timing");
    expect(i, 6, i % 2 === 0, "timing");
  }
  // Alignment
  const centres = ALIGN[version];
  for (const r of centres) {
    for (const c of centres) {
      if ((r === 6 && c === 6) || (r === 6 && c === size - 7) || (r === size - 7 && c === 6)) continue;
      for (let dr = -2; dr <= 2; dr++) {
        for (let dc = -2; dc <= 2; dc++) {
          expect(r + dr, c + dc, Math.max(Math.abs(dr), Math.abs(dc)) !== 1, "alignment");
        }
      }
    }
  }
  expect(4 * version + 9, 8, true, "dark module");
  // Format information, both copies (bit 14 first)
  const copy1 = [];
  for (let c = 0; c <= 8; c++) if (c !== 6) copy1.push([8, c]);
  for (let r = 7; r >= 0; r--) if (r !== 6) copy1.push([r, 8]);
  const copy2 = [];
  for (let r = size - 1; r >= size - 7; r--) copy2.push([r, 8]);
  for (let c = size - 8; c < size; c++) copy2.push([8, c]);
  const word = (cells) => cells.reduce((w, [r, c]) => {
    fn[r][c] = true;
    return (w << 1) | (at(r, c) ? 1 : 0);
  }, 0);
  const w1 = word(copy1);
  const w2 = word(copy2);
  const format = FORMATS.find((f) => f.word === w1);
  if (!format || w1 !== w2) throw new Error("format information does not check out");
  // Version information (7 and up), both copies
  if (version >= 7) {
    const expected = (version << 12) | polyRemainder(version, 6, 0b1111100100101, 13);
    for (let i = 0; i < 18; i++) {
      const dark = ((expected >> i) & 1) === 1;
      const a = Math.floor(i / 3);
      const b = size - 11 + (i % 3);
      expect(a, b, dark, "version information");
      expect(b, a, dark, "version information");
    }
  }
  // The data, in the zigzag
  const bits = [];
  let upward = true;
  for (let col = size - 1; col > 0; col -= 2) {
    if (col === 6) col--;
    for (let k = 0; k < size; k++) {
      const row = upward ? size - 1 - k : k;
      for (const c of [col, col - 1]) {
        if (!fn[row][c]) bits.push(at(row, c) !== MASK[format.mask](row, c) ? 1 : 0);
      }
    }
    upward = !upward;
  }
  const words = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) words.push(bits.slice(i, i + 8).reduce((w, b) => (w << 1) | b, 0));
  // De-interleave and check each block
  const table = LEVEL_M[version];
  if (format.level !== "M") throw new Error("level " + format.level + ", not M");
  const lengths = table.groups.flatMap(([count, length]) => new Array(count).fill(length));
  const blocks = lengths.map(() => []);
  let k = 0;
  for (let i = 0; i < Math.max(...lengths); i++) {
    lengths.forEach((length, b) => {
      if (i < length) blocks[b].push(words[k++]);
    });
  }
  for (let i = 0; i < table.ecc; i++) blocks.forEach((block) => block.push(words[k++]));
  if (k !== words.length) throw new Error("codeword count");
  for (const block of blocks) {
    for (let i = 0; i < table.ecc; i++) {
      let s = 0;
      for (const w of block) s = mul(s, EXP[i]) ^ w;
      if (s !== 0) throw new Error("Reed-Solomon syndrome is not zero");
    }
  }
  const data = blocks.flatMap((block, b) => block.slice(0, lengths[b]));
  // Byte mode
  let pos = 0;
  const read = (n) => {
    let v = 0;
    for (let i = 0; i < n; i++, pos++) v = (v << 1) | ((data[pos >> 3] >> (7 - (pos & 7))) & 1);
    return v;
  };
  if (read(4) !== 0b0100) throw new Error("not byte mode");
  const count = read(version <= 9 ? 8 : 16);
  const bytes = new Uint8Array(count);
  for (let i = 0; i < count; i++) bytes[i] = read(8);
  if (pos + 4 <= data.length * 8 && read(4) !== 0) throw new Error("no terminator");
  const text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  return { text, version, level: format.level, mask: format.mask };
}
