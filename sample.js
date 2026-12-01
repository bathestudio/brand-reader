// Loads a page in a headless Chromium browser (Edge or Chrome) and reports the colours and fonts the browser actually
// paints on the parts of the page that carry a brand: header and navigation, buttons, headings, links and large
// coloured bands. Cookie banners and photos are ignored.
//
// Uses the Chrome DevTools Protocol over Node's built-in WebSocket (Node 22 or later); nothing to install.
//
//   node sample.js BROWSER_PATH URL out.json [screenshot.png] [wait_ms]
const { spawn } = require("child_process");
const fs = require("fs"), os = require("os"), path = require("path");

const [browser, url, out, shot, waitArg] = process.argv.slice(2);
if (!browser || !url || !out) {
  console.error("usage: node sample.js BROWSER_PATH URL out.json [screenshot.png] [wait_ms]");
  process.exit(2);
}
if (typeof WebSocket === "undefined") {
  console.error("This needs Node 22 or later (for the built-in WebSocket).");
  process.exit(2);
}
const wait = parseInt(waitArg || "6000", 10);
const port = 9300 + Math.floor(Math.random() * 500);
const profile = fs.mkdtempSync(path.join(os.tmpdir(), "brand-reader-"));
const args = ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
  "--window-size=1440,1000", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check"];
if (process.env.BRAND_READER_NO_SANDBOX) args.push("--no-sandbox");  // e.g. running as root in a container
const proc = spawn(browser, [...args, "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const PROBE = `(async () => {
  const skip = /cookie|consent|cmplz|gdpr|onetrust|(^|[^a-z])cky-|borlabs|iubenda|termly|didomi/i;
  const out = [], vh = innerHeight * 2.2;
  const cls = (e) => (e.className && e.className.baseVal !== undefined) ? e.className.baseVal : (e.className || "");
  const vis = (el) => { const r = el.getBoundingClientRect(); return r.width > 2 && r.height > 2 && r.top < vh && r.bottom > 0; };
  const banned = (el) => { for (let e = el; e && e !== document.body; e = e.parentElement) if (skip.test((e.id || "") + " " + cls(e))) return true; return false; };
  const role = (el) => {
    const t = el.tagName.toLowerCase(), c = cls(el).toLowerCase();
    if (t === "button" || /\\bbtn|button|cta/.test(c) || (t === "input" && /submit|button/.test(el.type))) return "button";
    if (/^h[1-3]$/.test(t)) return "heading";
    if (t === "a") return "link";
    if (el.closest("header, nav, [class*=header], [id*=header], [class*=navbar], [class*=menu]")) return "header";
    return "block";
  };
  for (const el of document.querySelectorAll("body *")) {
    if (!vis(el) || banned(el)) continue;
    const cs = getComputedStyle(el); if (cs.visibility === "hidden" || cs.display === "none" || +cs.opacity < 0.5) continue;
    const r = el.getBoundingClientRect(), area = Math.min(r.width * r.height, 1440 * 400), rl = role(el);
    if (cs.backgroundImage === "none" && cs.backgroundColor && !/rgba\\(0, 0, 0, 0\\)|transparent/.test(cs.backgroundColor))
      out.push({ role: rl, prop: "bg", c: cs.backgroundColor, w: area });
    if (cs.backgroundImage.startsWith("linear-gradient") || cs.backgroundImage.startsWith("radial-gradient"))
      for (const m of cs.backgroundImage.matchAll(/rgba?\\([^)]*\\)/g)) out.push({ role: rl, prop: "bg", c: m[0], w: area / 2 });
    const own = [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent.trim()).join("");
    if (own.length) out.push({ role: rl, prop: "text", c: cs.color, w: own.length * parseFloat(cs.fontSize) * (parseInt(cs.fontWeight) >= 600 ? 1.5 : 1) });
    if (rl === "button" && parseFloat(cs.borderTopWidth) >= 1) out.push({ role: rl, prop: "border", c: cs.borderTopColor, w: r.width * 4 });
  }
  const fam = (sel) => { const e = [...document.querySelectorAll(sel)].find((x) => vis(x) && !banned(x)); return e ? getComputedStyle(e).fontFamily : ""; };
  const fonts = { h1: fam("h1"), h2: fam("h2"), h3: fam("h3"), p: fam("p"), body: getComputedStyle(document.body).fontFamily, button: fam("button, .btn, a[class*=btn]") };
  // logo: an image or svg near the top whose markup says "logo", else the first image in the header
  const cands = [...document.querySelectorAll("img, svg")].filter((e) => { const r = e.getBoundingClientRect(); return vis(e) && !banned(e) && r.top < 260 && r.width >= 60 && r.width < 700 && r.height < 220; });
  const score = (e) => { const s = (e.outerHTML.slice(0, 400) + " " + (e.parentElement ? e.parentElement.outerHTML.slice(0, 300) : "")).toLowerCase(); const r = e.getBoundingClientRect(), src = (e.currentSrc || e.src || "").toLowerCase(); return (s.includes("logo") ? 10 : 0) + (e.closest("header, [class*=header]") ? 3 : 0) + (r.top < 130 ? 4 : 0) - r.left / 300 - (/[.]jpe?g/.test(src) ? 8 : 0) - (r.height > 160 ? 6 : 0); };
  cands.sort((a, b) => score(b) - score(a));
  // up to four candidates, best first; the Python side drops any that turn out to be photographs
  const logos = [];
  for (const e of cands.filter((x) => score(x) > -2).slice(0, 4)) { const r = e.getBoundingClientRect();
    const lg = e.tagName.toLowerCase() === "img" ? { src: e.currentSrc || e.src, w: r.width, h: r.height } : { svg: e.outerHTML, w: r.width, h: r.height };
    // the background behind the logo, to spot a light logo that needs a dark background
    for (let p = e; p; p = p.parentElement) { const b = getComputedStyle(p).backgroundColor; if (b && !/rgba[(]0, 0, 0, 0[)]|transparent/.test(b)) { lg.behind = b; break; } }
    // fetch the bytes from inside the page, so the browser's own certificate checks and cookies apply
    if (lg.src) { try { const b = await (await fetch(lg.src)).blob(); lg.type = b.type;
      lg.data = await new Promise((res) => { const fr = new FileReader(); fr.onload = () => res(fr.result); fr.readAsDataURL(b); }); } catch (err) {} }
    logos.push(lg);
  }
  return JSON.stringify({ title: document.title, samples: out, fonts, logos,
    theme: (document.querySelector("meta[name=theme-color]") || {}).content || "" });
})()`;

(async () => {
  let ws;
  try {
    let tab;
    for (let i = 0; i < 40 && !tab; i++) { try { tab = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json(); } catch { await sleep(250); } }
    if (!tab) throw new Error("the browser did not start: check the browser path");
    ws = new WebSocket(tab.webSocketDebuggerUrl);
    await new Promise((r) => ws.addEventListener("open", r));
    let id = 0; const pending = {};
    ws.addEventListener("message", (m) => { const d = JSON.parse(m.data); if (d.id && pending[d.id]) { pending[d.id](d); delete pending[d.id]; } });
    const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending[i] = r; ws.send(JSON.stringify({ id: i, method, params })); });
    await send("Page.enable");
    await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
    await send("Page.navigate", { url });
    await sleep(wait);  // let fonts, scripts and lazy styles settle
    const res = await send("Runtime.evaluate", { expression: PROBE, returnByValue: true, awaitPromise: true });
    if (!res.result || !res.result.result || typeof res.result.result.value !== "string") throw new Error("could not read the page");
    fs.writeFileSync(out, res.result.result.value);
    if (shot) { const s = await send("Page.captureScreenshot", { format: "png" }); fs.writeFileSync(shot, Buffer.from(s.result.data, "base64")); }
  } catch (e) { console.error(String(e)); process.exitCode = 1; }
  finally { try { ws && ws.close(); } catch {} proc.kill(); setTimeout(() => { try { fs.rmSync(profile, { recursive: true, force: true }); } catch {} process.exit(); }, 800); }
})();
