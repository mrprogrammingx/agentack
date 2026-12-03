// A small QR code encoder for /build's "Your site is live" card (ISO/IEC 18004): byte mode,
// error correction level M, versions 1 to 10 (up to 213 bytes, far more than a site's
// address). Everything happens in the page: no CDN, no QR service, no request.
//
//   window.AgentackQR.encode(text)  -> { version, size, mask, dark(x, y) } or null
//   window.AgentackQR.svg(qr, quiet) -> an SVG document: dark modules on white, with a quiet
//                                       zone of `quiet` modules (4 if left out)
//
// tests/js/qr_logic.mjs decodes what this makes with its own reader and compares it with
// fixed vectors. Written for AgenTack after the structure of Project Nayuki's MIT-licensed
// QR Code generator; no code was copied.
(function () {
  "use strict";

  // Level M only. Index = version (1..10).
  const ECC_PER_BLOCK = [0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26];
  const BLOCKS = [0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5];
  const ECL_BITS = 0; // M is 00 in the format information
  const MAX_VERSION = 10;

  // Modules left for data and error correction once the function patterns are drawn.
  function rawModules(version) {
    let n = (16 * version + 128) * version + 64;
    if (version >= 2) {
      const align = Math.floor(version / 7) + 2;
      n -= (25 * align - 10) * align - 55;
      if (version >= 7) {
        n -= 36;
      }
    }
    return n;
  }

  function dataCodewords(version) {
    return Math.floor(rawModules(version) / 8) - ECC_PER_BLOCK[version] * BLOCKS[version];
  }

  // GF(256) with the polynomial x^8 + x^4 + x^3 + x^2 + 1.
  function gfMul(x, y) {
    let z = 0;
    for (let i = 7; i >= 0; i--) {
      z = (z << 1) ^ ((z >>> 7) * 0x11d);
      z ^= ((y >>> i) & 1) * x;
    }
    return z & 0xff;
  }

  function rsDivisor(degree) {
    const result = new Array(degree).fill(0);
    result[degree - 1] = 1;
    let root = 1;
    for (let i = 0; i < degree; i++) {
      for (let j = 0; j < degree; j++) {
        result[j] = gfMul(result[j], root);
        if (j + 1 < degree) {
          result[j] ^= result[j + 1];
        }
      }
      root = gfMul(root, 0x02);
    }
    return result;
  }

  function rsRemainder(data, divisor) {
    const result = divisor.map(function () {
      return 0;
    });
    for (const b of data) {
      const factor = b ^ result.shift();
      result.push(0);
      for (let i = 0; i < divisor.length; i++) {
        result[i] ^= gfMul(divisor[i], factor);
      }
    }
    return result;
  }

  // UTF-8 bytes of the text.
  function utf8(text) {
    const out = [];
    for (const ch of String(text)) {
      let c = ch.codePointAt(0);
      if (c < 0x80) {
        out.push(c);
      } else if (c < 0x800) {
        out.push(0xc0 | (c >> 6), 0x80 | (c & 63));
      } else if (c < 0x10000) {
        out.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
      } else {
        out.push(0xf0 | (c >> 18), 0x80 | ((c >> 12) & 63), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
      }
    }
    return out;
  }

  // The data codewords: mode, count, bytes, terminator, padding.
  function dataBits(bytes, version) {
    const bits = [];
    const put = function (value, length) {
      for (let i = length - 1; i >= 0; i--) {
        bits.push((value >>> i) & 1);
      }
    };
    put(0x4, 4);
    put(bytes.length, version <= 9 ? 8 : 16);
    for (const b of bytes) {
      put(b, 8);
    }
    const capacity = dataCodewords(version) * 8;
    put(0, Math.min(4, capacity - bits.length));
    put(0, (8 - (bits.length % 8)) % 8);
    for (let pad = 0xec; bits.length < capacity; pad ^= 0xec ^ 0x11) {
      put(pad, 8);
    }
    const words = [];
    for (let i = 0; i < bits.length; i += 8) {
      let w = 0;
      for (let j = 0; j < 8; j++) {
        w = (w << 1) | bits[i + j];
      }
      words.push(w);
    }
    return words;
  }

  // Splits into blocks, adds each block's error correction, and interleaves.
  function codewords(data, version) {
    const blocks = BLOCKS[version];
    const ecc = ECC_PER_BLOCK[version];
    const raw = Math.floor(rawModules(version) / 8);
    const shortBlocks = blocks - (raw % blocks);
    const shortLength = Math.floor(raw / blocks);
    const divisor = rsDivisor(ecc);
    const all = [];
    for (let i = 0, k = 0; i < blocks; i++) {
      const dataLength = shortLength - ecc + (i < shortBlocks ? 0 : 1);
      const part = data.slice(k, k + dataLength);
      k += dataLength;
      const block = part.concat(rsRemainder(part, divisor));
      if (i < shortBlocks) {
        block.splice(dataLength, 0, -1); // a gap, so every block is equally long
      }
      all.push(block);
    }
    const out = [];
    for (let i = 0; i < all[0].length; i++) {
      for (const block of all) {
        if (block[i] !== -1) {
          out.push(block[i]);
        }
      }
    }
    return out;
  }

  function alignmentPositions(version) {
    if (version === 1) {
      return [];
    }
    const count = Math.floor(version / 7) + 2;
    const size = version * 4 + 17;
    const step = Math.ceil((version * 4 + 4) / (count * 2 - 2)) * 2;
    const result = [6];
    for (let pos = size - 7; result.length < count; pos -= step) {
      result.splice(1, 0, pos);
    }
    return result;
  }

  function bchFormat(mask) {
    const data = (ECL_BITS << 3) | mask;
    let rem = data;
    for (let i = 0; i < 10; i++) {
      rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
    }
    return ((data << 10) | rem) ^ 0x5412;
  }

  function bchVersion(version) {
    let rem = version;
    for (let i = 0; i < 12; i++) {
      rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
    }
    return (version << 12) | rem;
  }

  const MASKS = [
    function (x, y) { return (x + y) % 2 === 0; },
    function (x, y) { return y % 2 === 0; },
    function (x) { return x % 3 === 0; },
    function (x, y) { return (x + y) % 3 === 0; },
    function (x, y) { return (Math.floor(x / 3) + Math.floor(y / 2)) % 2 === 0; },
    function (x, y) { return ((x * y) % 2) + ((x * y) % 3) === 0; },
    function (x, y) { return (((x * y) % 2) + ((x * y) % 3)) % 2 === 0; },
    function (x, y) { return (((x + y) % 2) + ((x * y) % 3)) % 2 === 0; },
  ];

  function Grid(version) {
    this.version = version;
    this.size = version * 4 + 17;
    this.modules = [];
    this.fixed = [];
    for (let y = 0; y < this.size; y++) {
      this.modules.push(new Array(this.size).fill(false));
      this.fixed.push(new Array(this.size).fill(false));
    }
  }

  Grid.prototype.set = function (x, y, dark) {
    this.modules[y][x] = dark;
    this.fixed[y][x] = true;
  };

  Grid.prototype.drawFunctions = function () {
    const size = this.size;
    for (let i = 0; i < size; i++) {
      this.set(6, i, i % 2 === 0);
      this.set(i, 6, i % 2 === 0);
    }
    const finder = (cx, cy) => {
      for (let dy = -4; dy <= 4; dy++) {
        for (let dx = -4; dx <= 4; dx++) {
          const x = cx + dx;
          const y = cy + dy;
          if (x >= 0 && x < size && y >= 0 && y < size) {
            const d = Math.max(Math.abs(dx), Math.abs(dy));
            this.set(x, y, d !== 2 && d !== 4);
          }
        }
      }
    };
    finder(3, 3);
    finder(size - 4, 3);
    finder(3, size - 4);
    const align = alignmentPositions(this.version);
    for (let i = 0; i < align.length; i++) {
      for (let j = 0; j < align.length; j++) {
        const corner = (i === 0 && j === 0) || (i === 0 && j === align.length - 1) || (i === align.length - 1 && j === 0);
        if (corner) {
          continue;
        }
        for (let dy = -2; dy <= 2; dy++) {
          for (let dx = -2; dx <= 2; dx++) {
            this.set(align[i] + dx, align[j] + dy, Math.max(Math.abs(dx), Math.abs(dy)) !== 1);
          }
        }
      }
    }
    this.drawFormat(0); // reserves the area; the real bits come once the mask is chosen
    if (this.version >= 7) {
      const bits = bchVersion(this.version);
      for (let i = 0; i < 18; i++) {
        const dark = ((bits >>> i) & 1) === 1;
        const a = size - 11 + (i % 3);
        const b = Math.floor(i / 3);
        this.set(a, b, dark);
        this.set(b, a, dark);
      }
    }
  };

  Grid.prototype.drawFormat = function (mask) {
    const bits = bchFormat(mask);
    const bit = (i) => ((bits >>> i) & 1) === 1;
    const size = this.size;
    for (let i = 0; i <= 5; i++) {
      this.set(8, i, bit(i));
    }
    this.set(8, 7, bit(6));
    this.set(8, 8, bit(7));
    this.set(7, 8, bit(8));
    for (let i = 9; i < 15; i++) {
      this.set(14 - i, 8, bit(i));
    }
    for (let i = 0; i < 8; i++) {
      this.set(size - 1 - i, 8, bit(i));
    }
    for (let i = 8; i < 15; i++) {
      this.set(8, size - 15 + i, bit(i));
    }
    this.set(8, size - 8, true); // the dark module
  };

  // Places the codewords in the zigzag order: two columns at a time, right to left,
  // up then down, stepping over the vertical timing column.
  Grid.prototype.drawData = function (words) {
    const size = this.size;
    let i = 0;
    for (let right = size - 1; right >= 1; right -= 2) {
      if (right === 6) {
        right = 5;
      }
      for (let v = 0; v < size; v++) {
        for (let j = 0; j < 2; j++) {
          const x = right - j;
          const upward = ((right + 1) & 2) === 0;
          const y = upward ? size - 1 - v : v;
          if (!this.fixed[y][x]) {
            if (i < words.length * 8) {
              this.modules[y][x] = ((words[i >>> 3] >>> (7 - (i & 7))) & 1) === 1;
            }
            i++;
          }
        }
      }
    }
  };

  Grid.prototype.applyMask = function (mask) {
    const test = MASKS[mask];
    for (let y = 0; y < this.size; y++) {
      for (let x = 0; x < this.size; x++) {
        if (!this.fixed[y][x] && test(x, y)) {
          this.modules[y][x] = !this.modules[y][x];
        }
      }
    }
  };

  // The four penalty rules of the standard; the mask with the lowest score is used.
  Grid.prototype.penalty = function () {
    const size = this.size;
    const m = this.modules;
    let score = 0;
    const line = (get) => {
      let run = 1;
      for (let i = 1; i <= size; i++) {
        if (i < size && get(i) === get(i - 1)) {
          run++;
        } else {
          if (run >= 5) {
            score += 3 + run - 5;
          }
          run = 1;
        }
      }
      const pattern = [true, false, true, true, true, false, true];
      for (let i = 0; i + 7 <= size; i++) {
        let match = true;
        for (let k = 0; k < 7 && match; k++) {
          match = get(i + k) === pattern[k];
        }
        if (!match) {
          continue;
        }
        const light = (from, to) => {
          for (let k = from; k < to; k++) {
            if (k >= 0 && k < size && get(k)) {
              return false;
            }
          }
          return true;
        };
        if (light(i - 4, i) || light(i + 7, i + 11)) {
          score += 40;
        }
      }
    };
    for (let y = 0; y < size; y++) {
      line((x) => m[y][x]);
    }
    for (let x = 0; x < size; x++) {
      line((y) => m[y][x]);
    }
    for (let y = 0; y + 1 < size; y++) {
      for (let x = 0; x + 1 < size; x++) {
        const c = m[y][x];
        if (c === m[y][x + 1] && c === m[y + 1][x] && c === m[y + 1][x + 1]) {
          score += 3;
        }
      }
    }
    let dark = 0;
    for (const row of m) {
      for (const c of row) {
        dark += c ? 1 : 0;
      }
    }
    const total = size * size;
    score += Math.floor(Math.abs(dark * 20 - total * 10) / total) * 10;
    return score;
  };

  function encode(text) {
    const bytes = utf8(text);
    let version = 1;
    while (version <= MAX_VERSION && 4 + (version <= 9 ? 8 : 16) + bytes.length * 8 > dataCodewords(version) * 8) {
      version++;
    }
    if (version > MAX_VERSION) {
      return null;
    }
    const words = codewords(dataBits(bytes, version), version);
    let best = null;
    let bestScore = Infinity;
    for (let mask = 0; mask < 8; mask++) {
      const grid = new Grid(version);
      grid.drawFunctions();
      grid.drawData(words);
      grid.applyMask(mask);
      grid.drawFormat(mask);
      const score = grid.penalty();
      if (score < bestScore) {
        best = { grid: grid, mask: mask };
        bestScore = score;
      }
    }
    const modules = best.grid.modules;
    return {
      version: version,
      size: best.grid.size,
      mask: best.mask,
      dark: function (x, y) {
        return x >= 0 && y >= 0 && x < modules.length && y < modules.length && modules[y][x];
      },
    };
  }

  // One path of unit squares: crisp at any size, dark (#000) on a white background.
  function svg(qr, quiet) {
    const border = typeof quiet === "number" && quiet >= 0 ? Math.floor(quiet) : 4;
    const n = qr.size + border * 2;
    const parts = [];
    for (let y = 0; y < qr.size; y++) {
      for (let x = 0; x < qr.size; x++) {
        if (qr.dark(x, y)) {
          parts.push("M" + (x + border) + "," + (y + border) + "h1v1h-1z");
        }
      }
    }
    return (
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ' + n + " " + n + '" shape-rendering="crispEdges">' +
      '<rect width="' + n + '" height="' + n + '" fill="#ffffff"/>' +
      '<path d="' + parts.join("") + '" fill="#000000"/></svg>'
    );
  }

  window.AgentackQR = { encode: encode, svg: svg };
})();
