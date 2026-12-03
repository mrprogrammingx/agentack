# AgenTack demo video

A 58-second launch video: the AgenTack logo builds itself, someone asks /build for
"A website for my bakery", the builder asks three questions, plans, writes, checks and
reviews, the invented Golden Crust Bakery site drops into place block by block, goes live
at golden-crust-bakery.agentack.site with a QR code and a phone, turns blue on request
(v1 to v2), and the video closes on "Ask. Build. Live." and a voice saying "AgenTack".

It is one HTML page (`index.html`, `style.css`, `scene.js`) drawn in CSS 3D. Every frame is
a pure function of the time (`window.seek(t)`): no CSS animations, transitions or timers,
so a render is exact and the same every time. The QR code comes from the site's own
encoder, `../app/ui/qr.js`.

## Preview

Serve the repository root and open the page (it loads `../app/ui/qr.js`):

```bash
python3 -m http.server 8390 --bind 127.0.0.1
```

Then open http://localhost:8390/demo-video/ . Play, scrub, or switch to the vertical cut;
`?t=38` opens at a given second.

## Render

Needs Google Chrome (or Chromium) and ffmpeg with libx264; no npm packages.

```bash
node demo-video/render.mjs
```

It writes, into `demo-video/out/` (kept out of git):

- `agentack-demo.mp4`: 1920x1080, 30 fps, H.264, BT.709, no sound
- `agentack-demo-vertical.mp4`: 1080x1920 for social, no sound
- `agentack-demo-sound.mp4`, `agentack-demo-vertical-sound.mp4`: the same with music and the
  closing voice (H.264 Main profile, AAC), when `music.mp3` and `voice.mp3` are here
- `poster.png`, `poster-vertical.png` and `stills/*.png`

Options: `--only wide|tall|stills|sound`, `--from 20 --to 26` for a slice, `--workers 4`,
`--fps 60`. `CHROME_PATH` and `FFMPEG_PATH` override where the tools are found.
A full render takes a few minutes. If Chrome stops answering a frame, the renderer retries
it in a new tab.

## Sound

`music.mp3` (the music) and `voice.mp3` (the closing "AgenTack") sit in this folder and are
kept out of git, like the renders: add your own licensed copies. The mix is in
`render.mjs` (`MUSIC_FROM`, `MUSIC_FADE_AT`, `VOICE_AT`): the track starts 1.8 s in, so its
drop lands as the first site block falls in (24.3 s); it fades over the closing logo and has
ended by 53.5 s, and the voice comes in at 55.5 s.

## On the site and in the README

The home page plays `app/ui/media/agentack-demo.mp4` (the sound version, web-sized) with
`app/ui/media/agentack-demo-poster.jpg`; the README links `docs/images/agentack-demo.mp4`
(the same, without sound). After a new render, make them again:

```bash
ffmpeg -y -i demo-video/out/agentack-demo-sound.mp4 -c:v libx264 -preset slow -profile:v main -level 4.0 -pix_fmt yuv420p -crf 24 -maxrate 4M -bufsize 8M -g 60 -c:a aac -b:a 128k -ar 48000 -movflags +faststart -map_metadata -1 app/ui/media/agentack-demo.mp4
```

```bash
ffmpeg -y -i app/ui/media/agentack-demo.mp4 -an -c:v copy -movflags +faststart -map_metadata -1 docs/images/agentack-demo.mp4
```

```bash
ffmpeg -y -i demo-video/out/poster.png -vf scale=1152:-2 -q:v 8 -map_metadata -1 app/ui/media/agentack-demo-poster.jpg && cp app/ui/media/agentack-demo-poster.jpg docs/images/
```

Wide and high-density screens get the full-size frame (a `srcset` picks it; keep it under 160 KB):

```bash
ffmpeg -y -i demo-video/out/poster.png -q:v 8 -map_metadata -1 app/ui/media/agentack-demo-poster-1920.jpg
```

Phones (up to 40rem wide) get the vertical cut instead, `app/ui/media/agentack-demo-vertical.mp4`
with `app/ui/media/agentack-demo-vertical-poster.jpg` (keep the poster under 80 KB):

```bash
ffmpeg -y -i demo-video/out/agentack-demo-vertical-sound.mp4 -c:v libx264 -preset slow -profile:v main -level 4.0 -pix_fmt yuv420p -crf 24 -maxrate 4M -bufsize 8M -g 60 -c:a aac -b:a 128k -ar 48000 -movflags +faststart -map_metadata -1 app/ui/media/agentack-demo-vertical.mp4
```

```bash
ffmpeg -y -i demo-video/out/poster-vertical.png -vf scale=720:-2 -q:v 8 -map_metadata -1 app/ui/media/agentack-demo-vertical-poster.jpg
```

## Changing it

- Timing: every scene's times are in `scene.js` (search for the seconds, e.g. `35.0` for
  the live moment). Captions are in `CAPS`, the camera in `L.cam`, the cursor in `CUR`.
- Text: the chat, questions and the bakery site are in the template strings in `scene.js`.
- Colours and type: `style.css`, using the brand tokens from `app/ui/ui.css`.
