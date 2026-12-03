// Renders the demo frame by frame: headless Chrome draws index.html at an exact time
// (window.seek), takes a PNG of it, and ffmpeg encodes the PNGs to H.264.
// No npm packages: it drives the Chrome you already have over the DevTools pipe.
//
//   node demo-video/render.mjs                 everything: wide, vertical, poster, stills
//   node demo-video/render.mjs --only wide     one of: wide, tall, stills, sound
//   node demo-video/render.mjs --from 20 --to 26 --only wide   a quick slice
//
// CHROME_PATH and FFMPEG_PATH override where Chrome and ffmpeg are found.
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const OUT = join(HERE, "out");
const PAGE = pathToFileURL(join(HERE, "index.html")).href;

const args = process.argv.slice(2);
const opt = (name, fallback) => {
  const i = args.indexOf("--" + name);
  return i >= 0 && args[i + 1] !== undefined ? args[i + 1] : fallback;
};
const ONLY = opt("only", "all");
const FPS = Number(opt("fps", "30"));
const WORKERS = Math.max(1, Number(opt("workers", "4")));
const FROM = Number(opt("from", "0"));
const TO = opt("to", null);

const CHROME_CANDIDATES = [
  process.env.CHROME_PATH,
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/Applications/Chromium.app/Contents/MacOS/Chromium",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/usr/bin/chromium-browser",
].filter(Boolean);
const CHROME = CHROME_CANDIDATES.find((p) => existsSync(p));
const FFMPEG = process.env.FFMPEG_PATH || "ffmpeg";
if (!CHROME) {
  console.error("Chrome not found. Set CHROME_PATH to a Chrome or Chromium binary.");
  process.exit(1);
}

const POSTER_T = 38.2;
const STILLS = [
  ["01-logo", 3.9],
  ["02-prompt", 11.0],
  ["03-questions", 19.8],
  ["04-building", 28.6],
  ["05-live", 38.2],
  ["06-make-it-blue", 46.9],
  ["07-close", 54.6],
];

// ---------- a tiny DevTools-protocol client over --remote-debugging-pipe ----------
class CDP {
  constructor(proc) {
    this.out = proc.stdio[3];
    this.id = 0;
    this.pending = new Map();
    this.waiters = [];
    let buf = Buffer.alloc(0);
    proc.stdio[4].on("data", (chunk) => {
      buf = Buffer.concat([buf, chunk]);
      let end;
      while ((end = buf.indexOf(0)) >= 0) {
        const msg = JSON.parse(buf.subarray(0, end).toString("utf8"));
        buf = buf.subarray(end + 1);
        this.dispatch(msg);
      }
    });
  }
  dispatch(msg) {
    if (msg.id !== undefined) {
      const p = this.pending.get(msg.id);
      if (!p) return;
      this.pending.delete(msg.id);
      if (msg.error) p.reject(new Error(`${p.method}: ${msg.error.message}`));
      else p.resolve(msg.result);
      return;
    }
    this.waiters = this.waiters.filter((w) => {
      if (w.method === msg.method && w.sessionId === msg.sessionId) { w.resolve(msg.params); return false; }
      return true;
    });
  }
  send(method, params = {}, sessionId) {
    const id = ++this.id;
    const msg = { id, method, params };
    if (sessionId) msg.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject, method });
      this.out.write(JSON.stringify(msg) + "\0");
    });
  }
  once(method, sessionId) {
    return new Promise((resolve) => this.waiters.push({ method, sessionId, resolve }));
  }
}

async function launch(width, height) {
  const profile = mkdtempSync(join(tmpdir(), "agentack-demo-chrome-"));
  const proc = spawn(CHROME, [
    "--headless=new",
    "--remote-debugging-pipe",
    `--user-data-dir=${profile}`,
    "--no-first-run",
    "--no-default-browser-check",
    "--hide-scrollbars",
    "--mute-audio",
    "--force-color-profile=srgb",
    "--font-render-hinting=none",
    "--allow-file-access-from-files",
    "--disable-background-timer-throttling",
    "--disable-renderer-backgrounding",
    "--disable-backgrounding-occluded-windows",
    `--window-size=${width},${height}`,
    "about:blank",
  ], { stdio: ["ignore", "ignore", "pipe", "pipe", "pipe"] });
  let stderr = "";
  proc.stderr.on("data", (d) => (stderr = (stderr + d).slice(-4000)));
  proc.on("exit", (code) => {
    if (code && !proc.closing) console.error(`Chrome exited (${code}):\n${stderr}`);
  });
  const cdp = new CDP(proc);
  const close = () => { proc.closing = true; proc.kill(); try { rmSync(profile, { recursive: true, force: true }); } catch {} };
  return { cdp, close };
}

async function openPage(cdp, layout, width, height) {
  const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
  await cdp.send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false }, sessionId);
  await cdp.send("Page.enable", {}, sessionId);
  const loaded = cdp.once("Page.loadEventFired", sessionId);
  await cdp.send("Page.navigate", { url: `${PAGE}?render=1&layout=${layout}` }, sessionId);
  await loaded;
  const ok = await cdp.send("Runtime.evaluate", { expression: "window.sceneReady", awaitPromise: true, returnByValue: true }, sessionId);
  if (!ok.result || ok.result.value !== true) throw new Error("The scene did not load (is ../app/ui/qr.js there?)");
  return sessionId;
}

const withTimeout = (p, ms, what) => Promise.race([p, new Promise((_, rej) => setTimeout(() => rej(new Error(what + " timed out")), ms))]);

// Headless Chrome now and then stops answering one tab; give each frame 15 s, then open a
// fresh tab and draw that frame again (up to three tries).
async function frameWithRetry(cdp, worker, layout, width, height, t) {
  for (let attempt = 1; ; attempt++) {
    try {
      return await withTimeout(frameAt(cdp, worker.session, t), 15000, `frame at ${t.toFixed(3)} s`);
    } catch (err) {
      if (attempt >= 3) throw err;
      process.stdout.write(`\n${err.message}; retrying in a new tab\n`);
      worker.session = await withTimeout(openPage(cdp, layout, width, height), 30000, "opening a tab");
    }
  }
}

async function frameAt(cdp, sessionId, t) {
  const ev = await cdp.send("Runtime.evaluate", {
    expression: `seek(${t}); document.body.offsetHeight; new Promise((r) => { const d = setTimeout(r, 250); requestAnimationFrame(() => requestAnimationFrame(() => { clearTimeout(d); r(); })); })`,
    awaitPromise: true,
  }, sessionId);
  if (ev.exceptionDetails) throw new Error("seek failed: " + JSON.stringify(ev.exceptionDetails));
  const shot = await cdp.send("Page.captureScreenshot", { format: "png", optimizeForSpeed: true }, sessionId);
  return Buffer.from(shot.data, "base64");
}

function encoder(file, width, height) {
  const ff = spawn(FFMPEG, [
    "-y", "-loglevel", "error",
    "-f", "image2pipe", "-framerate", String(FPS), "-c:v", "png", "-i", "-",
    "-vf", `scale=${width}:${height}:out_color_matrix=bt709:out_range=tv,format=yuv420p`,
    "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-profile:v", "high",
    "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
    "-movflags", "+faststart",
    file,
  ], { stdio: ["pipe", "inherit", "inherit"] });
  const done = new Promise((resolve, reject) => ff.on("exit", (c) => (c === 0 ? resolve() : reject(new Error(`ffmpeg exited ${c}`)))));
  return { ff, done };
}

async function renderVideo(layout, file) {
  const [width, height] = layout === "tall" ? [1080, 1920] : [1920, 1080];
  const { cdp, close } = await launch(width, height);
  try {
    const duration = (await (async () => {
      const s = await openPage(cdp, layout, width, height);
      const d = await cdp.send("Runtime.evaluate", { expression: "window.DURATION", returnByValue: true }, s);
      return { first: s, d: d.result.value };
    })());
    const end = TO !== null ? Number(TO) : duration.d;
    const first = Math.round(FROM * FPS), last = Math.round(end * FPS);
    const total = last - first;
    const sessions = [duration.first];
    for (let i = 1; i < WORKERS; i++) sessions.push(await openPage(cdp, layout, width, height));

    const { ff, done } = encoder(file, width, height);
    const ready = new Map();
    let next = first, written = first;
    const started = Date.now();
    let flushing = Promise.resolve();
    const flush = () => (flushing = flushing.then(async () => {
      while (ready.has(written)) {
        const png = ready.get(written);
        ready.delete(written);
        written++;
        if (!ff.stdin.write(png)) await new Promise((r) => ff.stdin.once("drain", r));
      }
      const n = written - first;
      if (n % 30 === 0 || n === total) {
        const fps = n / ((Date.now() - started) / 1000);
        process.stdout.write(`\r${layout}: ${n}/${total} frames (${fps.toFixed(1)} fps)   `);
      }
    }));
    await Promise.all(sessions.map(async (session) => {
      const worker = { session };
      while (next < last) {
        const i = next++;
        while (i - written > 90) await new Promise((r) => setTimeout(r, 20)); // keep memory bounded
        ready.set(i, await frameWithRetry(cdp, worker, layout, width, height, i / FPS));
        await flush();
      }
    }));
    await flushing;
    ff.stdin.end();
    await done;
    process.stdout.write("\n");
    console.log("wrote " + file);
  } finally {
    close();
  }
}

// The poster has no caption: a video player's controls sit over the bottom of the picture,
// right where the captions are.
async function posterAt(cdp, s) {
  const toggle = (v) => cdp.send("Runtime.evaluate", { expression: `document.getElementById("capwrap").style.display = "${v}"` }, s);
  await toggle("none");
  const png = await frameAt(cdp, s, POSTER_T);
  await toggle("");
  return png;
}

async function renderStills() {
  for (const layout of ["wide", "tall"]) {
    const [width, height] = layout === "tall" ? [1080, 1920] : [1920, 1080];
    const { cdp, close } = await launch(width, height);
    try {
      const s = await openPage(cdp, layout, width, height);
      if (layout === "wide") {
        writeFileSync(join(OUT, "poster.png"), await posterAt(cdp, s));
        mkdirSync(join(OUT, "stills"), { recursive: true });
        for (const [name, t] of STILLS) writeFileSync(join(OUT, "stills", `${name}.png`), await frameAt(cdp, s, t));
      } else {
        writeFileSync(join(OUT, "poster-vertical.png"), await posterAt(cdp, s));
      }
    } finally {
      close();
    }
  }
  console.log("wrote out/poster.png, out/poster-vertical.png and out/stills/");
}

// ---------- sound: music and the closing voice, into "-sound" copies ----------
// The silent files are for the README and autoplay; the "-sound" ones for the home page
// (played on click) and social. music.mp3 and voice.mp3 sit next to this script and are
// kept out of git. Times are in video seconds.
const MUSIC = join(HERE, "music.mp3");
const VOICE = join(HERE, "voice.mp3");
const MUSIC_FROM = 1.8; // where in the track the video starts: its drop lands on the first site block (24.3 s)
const MUSIC_FADE_AT = 51.2; // the track's breakdown, as the closing logo settles
const MUSIC_FADE_FOR = 2.3; // so the music has ended by 53.5 s
const VOICE_AT = 55.5; // two seconds after the music: "AgenTack"

async function mixSound(video, out) {
  const duration = (await new Promise((resolve, reject) => {
    const p = spawn("ffprobe", ["-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video]);
    let o = "";
    p.stdout.on("data", (d) => (o += d));
    p.on("exit", (c) => (c === 0 ? resolve(parseFloat(o)) : reject(new Error("ffprobe failed"))));
  }));
  const ms = Math.round(VOICE_AT * 1000);
  const graph = [
    `[1:a]atrim=start=${MUSIC_FROM},asetpts=PTS-STARTPTS,afade=t=in:d=0.25,afade=t=out:st=${MUSIC_FADE_AT}:d=${MUSIC_FADE_FOR},atrim=0:${MUSIC_FADE_AT + MUSIC_FADE_FOR}[m]`,
    `[2:a]silenceremove=start_periods=1:start_threshold=-45dB,aformat=channel_layouts=stereo,volume=9dB,adelay=${ms}|${ms}[v]`,
    `[m][v]amix=inputs=2:duration=longest:normalize=0,apad,atrim=0:${duration},loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[a]`,
  ].join(";");
  await new Promise((resolve, reject) => {
    const p = spawn(FFMPEG, ["-y", "-loglevel", "error", "-i", video, "-i", MUSIC, "-i", VOICE, "-filter_complex", graph,
      "-map", "0:v", "-map", "[a]",
      // Main profile, level 4.0 and a bitrate cap: plays in every browser and phone, and stays web-sized.
      "-c:v", "libx264", "-preset", "slow", "-profile:v", "main", "-level", "4.0", "-pix_fmt", "yuv420p", "-crf", "20",
      "-maxrate", "8M", "-bufsize", "16M", "-g", "60",
      "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-brand", "mp42", out], { stdio: "inherit" });
    p.on("exit", (c) => (c === 0 ? resolve() : reject(new Error(`ffmpeg (sound) exited ${c}`))));
  });
  console.log("wrote " + out);
}

async function mixAll() {
  if (!existsSync(MUSIC) || !existsSync(VOICE)) {
    console.log("No music.mp3 and voice.mp3 next to render.mjs: skipping the versions with sound.");
    return;
  }
  for (const [v, o] of [["agentack-demo.mp4", "agentack-demo-sound.mp4"], ["agentack-demo-vertical.mp4", "agentack-demo-vertical-sound.mp4"]]) {
    if (existsSync(join(OUT, v))) await mixSound(join(OUT, v), join(OUT, o));
  }
}

mkdirSync(OUT, { recursive: true });
if (ONLY === "all" || ONLY === "stills") await renderStills();
if (ONLY === "all" || ONLY === "wide") await renderVideo("wide", join(OUT, "agentack-demo.mp4"));
if (ONLY === "all" || ONLY === "tall") await renderVideo("tall", join(OUT, "agentack-demo-vertical.mp4"));
if (ONLY === "all" || ONLY === "sound") await mixAll();
