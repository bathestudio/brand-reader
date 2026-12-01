"""Brand reader: give it a website and it works out the logo, colours and fonts, with accessibility contrast checks,
so your own screens and documents can carry that organisation's brand.

What it does:
  1. Opens the home page in a headless Chromium browser (Edge or Chrome, via sample.js) and reads the colours the
     browser actually paints on the brand-carrying parts: buttons, headings, links, header and coloured bands.
     Cookie banners and photos are ignored.
  2. Finds the logo and reads its colours. The logo decides which colour is primary where the page uses it too.
  3. Picks roles: primary, up to two accents, dark text, light background; fonts for headings and body (with a free
     fallback for licensed fonts).
  4. Checks contrast (WCAG 2.2 AA, 4.5:1): primary as text on white and text on primary; darkens if needed.
  5. Writes brand.json, brand.css, the logo, a screenshot of the site and a preview (HTML, PDF and PNG).

  python brand_reader.py https://www.example.com [--out brand-output] [--name "Organisation name"]
"""
import argparse, base64, colorsys, datetime, html, io, json, os, platform, re, shutil, subprocess, sys
import urllib.parse, urllib.request
from collections import Counter

__version__ = "0.1.0"
HERE = os.path.dirname(os.path.abspath(__file__))
UA = f"brand-reader/{__version__}"
GENERIC = {"serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "inherit", "initial", "unset",
           "-apple-system", "blinkmacsystemfont", "segoe ui", "roboto", "helvetica neue", "arial", "helvetica",
           "noto sans", "apple color emoji", "segoe ui emoji", "segoe ui symbol", "noto color emoji", "var"}
ICON_FONTS = re.compile(r"awesome|icon|glyph|dashicons|eicons|swiper|slick|revicons|fa-|elementskit|themify|lineicons|ionicons|material", re.I)
SERIF_HINT = re.compile(r"serif|garamond|georgia|playfair|merriweather|lora|baskerville|caslon|times|cormorant|libre|crimson|spectral|dm serif|bodoni|didot", re.I)


# ---------- finding a browser ----------
def find_browser(explicit=""):
    """Path to Edge or Chrome (or Chromium). Order: --browser, $BRAND_READER_BROWSER, usual install places, PATH."""
    for p in (explicit, os.environ.get("BRAND_READER_BROWSER", "")):
        if p:
            if os.path.exists(p) or shutil.which(p):
                return shutil.which(p) or p
            raise SystemExit(f"browser not found: {p}")
    system = platform.system()
    if system == "Windows":
        roots = [os.environ.get(k, "") for k in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
        rel = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe", r"Chromium\Application\chrome.exe"]
        places = [os.path.join(r, x) for x in rel for r in roots if r]
    elif system == "Darwin":
        places = ["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                  "/Applications/Chromium.app/Contents/MacOS/Chromium"]
        places += [os.path.expanduser("~" + p) for p in places]
    else:
        places = []
    for p in places:
        if os.path.exists(p):
            return p
    for name in ("microsoft-edge", "microsoft-edge-stable", "msedge", "google-chrome", "google-chrome-stable",
                 "chromium", "chromium-browser", "chrome"):
        p = shutil.which(name)
        if p:
            return p
    raise SystemExit("No Edge or Chrome found. Install one, or pass --browser PATH (or set BRAND_READER_BROWSER).")


def fetch(url, binary=False, limit=4_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=25) as r:
        b = r.read(limit)
        return (b, r.geturl(), r.headers.get_content_type()) if binary else (b.decode(r.headers.get_content_charset() or "utf-8", "replace"), r.geturl())


# ---------- colour maths ----------
def hex_of(c):
    return "#%02x%02x%02x" % c


def parse_colour(s):
    s = s.strip().lower()
    m = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})([0-9a-f]{2})?", s)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        if m.group(2) and int(m.group(2), 16) < 128:
            return None  # mostly transparent
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    m = re.fullmatch(r"rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)(?:\s*[,/]\s*([\d.]+%?))?\s*\)", s)
    if m:
        if m.group(4):
            a = float(m.group(4).rstrip("%")) / (100 if m.group(4).endswith("%") else 1)
            if a < 0.5:
                return None
        return tuple(min(255, int(m.group(i))) for i in (1, 2, 3))
    return None


def lum(c):
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(v) for v in c)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def hls(c):
    return colorsys.rgb_to_hls(*(v / 255 for v in c))


def sat(c):
    h, l, s = hls(c)
    return s if 0.06 < l < 0.94 else 0


def dist(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


def darken_to(c, bg=(255, 255, 255), target=4.5):
    """Same hue, darker, until it reads as text on bg."""
    h, l, s = hls(c)
    while contrast(c, bg) < target and l > 0.05:
        l -= 0.02
        c = tuple(round(v * 255) for v in colorsys.hls_to_rgb(h, l, s))
    return c


# Common licensed fonts -> the closest free (Google) font, used when the licensed one isn't available
LICENSED = {"museo sans": "Nunito Sans", "proxima nova": "Montserrat", "avenir": "Nunito Sans", "avenir next": "Nunito Sans",
            "gotham": "Montserrat", "futura": "Jost", "brandon grotesque": "Josefin Sans", "gill sans": "Lato",
            "helvetica neue": "Inter", "frutiger": "Hind", "myriad pro": "PT Sans", "din": "Barlow", "trade gothic": "Archivo Narrow",
            "freight text": "Source Serif 4", "minion pro": "Crimson Pro", "museo": "Nunito", "sofia pro": "Mulish", "circular": "DM Sans"}
KNOWN_FREE = {"Montserrat", "Open Sans", "Lato", "Roboto", "Poppins", "Raleway", "Inter", "Nunito", "Nunito Sans",
              "Source Sans Pro", "Source Sans 3", "Merriweather", "Playfair Display", "Lora", "PT Sans", "Work Sans",
              "Mulish", "DM Sans", "Barlow", "Oswald", "Rubik", "Karla", "Libre Baskerville", "EB Garamond", "Jost", "Manrope"}


def real_font(x):
    x = (x or "").strip()
    return bool(x) and x.lower() not in GENERIC and not x.lower().startswith("var(") and not ICON_FONTS.search(x) \
        and not re.search(r"\d|!|px|em\b|inherit|woocommerce|consolas|courier|monaco|menlo", x, re.I)


def free_font(name, serif):
    """(font to use, fallback stack, note)."""
    fb = "Georgia, serif" if serif else "Arial, sans-serif"
    if not name:
        return ("Cambria" if serif else "Calibri"), fb, "no font found on the site"
    if name in KNOWN_FREE:
        return name, fb, "free (Google Fonts)"
    sub = LICENSED.get(name.lower())
    if sub:
        return name, f"'{sub}', {fb}", f"licensed font: used where installed, otherwise {sub} (free, close match)"
    return name, fb, "not on Google Fonts: used where installed, otherwise " + fb.split(",")[0]


def tidy_font(x):
    """Web-font names often carry the weight and lose their spaces: 'SourceSansProBold' -> 'Source Sans Pro'."""
    x = re.sub(r"[-_ ]?(Regular|Bold|Light|Medium|Semi[Bb]old|Extra[Bb]old|Black|Thin|Book|Italic|Roman|Web(font)?)+$", "", x)
    if " " not in x and re.search(r"[a-z][A-Z]", x):
        x = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", x)
    return x.strip() or x


def first_font(stack):
    for x in (stack or "").split(","):
        x = x.strip().strip("'\"")
        if real_font(x):
            return tidy_font(x)
    return ""


# ---------- reading the site ----------
ROLE_W = {("button", "bg"): 6, ("button", "border"): 3, ("button", "text"): 2, ("heading", "text"): 5, ("link", "text"): 3,
          ("header", "bg"): 2, ("header", "text"): 2, ("link", "bg"): 4, ("block", "bg"): 1, ("block", "text"): 1}


def sample(url, folder, browser, wait_ms):
    out, shot = os.path.join(folder, "sample.json"), os.path.join(folder, "site.png")
    if os.path.exists(out):
        os.remove(out)
    if not shutil.which("node"):
        raise SystemExit("Node.js (version 22 or later) is needed: https://nodejs.org")
    r = subprocess.run(["node", os.path.join(HERE, "sample.js"), browser, url, out, shot, str(wait_ms)],
                       capture_output=True, text=True, timeout=180)
    if not os.path.exists(out):
        raise SystemExit("Couldn't load the site in the browser. " + (r.stderr or "").strip())
    with open(out, encoding="utf8") as f:
        return json.load(f)


def _pil():
    try:
        from PIL import Image
        return Image
    except ImportError:
        return None


def logo_colours(path):
    """Saturated colours in the logo, by share. SVG: fills and gradient stops. Raster: quantised pixels."""
    cols = Counter()
    if path.endswith(".svg"):
        with open(path, encoding="utf8", errors="replace") as f:
            t = f.read()
        for tok in re.findall(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|rgba?\([^)]*\)", t):
            c = parse_colour(tok)
            if c:
                cols[c] += 1
    else:
        Image = _pil()
        if not Image:
            return []
        im = Image.open(path).convert("RGBA")
        im.thumbnail((240, 240))
        px = [im.getpixel((x, y)) for x in range(im.width) for y in range(im.height)]
        for p in px:
            if p[3] > 200:
                cols[tuple(v // 8 * 8 for v in p[:3])] += 1
    total = sum(cols.values()) or 1
    merged = []
    for c, n in cols.most_common():
        if sat(c) < 0.25:
            continue
        for m in merged:
            if dist(m[0], c) < 40:
                m[1] += n
                break
        else:
            merged.append([c, n])
    return [(c, n / total) for c, n in merged if n / total > 0.02]


def photographic(path):
    """A logo has a handful of flat colours; a photograph has thousands."""
    Image = _pil()
    if path.endswith(".svg") or not Image:
        return False
    im = Image.open(path).convert("RGB")
    im.thumbnail((160, 160))
    colours = {tuple(v // 16 for v in im.getpixel((x, y))) for x in range(im.width) for y in range(im.height)}
    return len(colours) > 450


def get_logo(lg, folder):
    if not lg:
        return None, "", []
    if lg.get("svg"):
        path = os.path.join(folder, "logo.svg")
        svg = lg["svg"] if "xmlns" in lg["svg"] else lg["svg"].replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)
        with open(path, "w", encoding="utf8") as f:
            f.write(svg)
    else:
        if lg.get("data", "").startswith("data:"):
            head, b64 = lg["data"].split(",", 1)
            b, final, ctype = base64.b64decode(b64), lg["src"], head[5:].split(";")[0]
        else:
            b, final, ctype = fetch(lg["src"], binary=True)
        if "svg" in ctype or final.lower().split("?")[0].endswith(".svg"):
            path = os.path.join(folder, "logo.svg")
            with open(path, "wb") as f:
                f.write(b)
        else:
            Image = _pil()
            if not Image:
                raise SystemExit("Pillow is needed for image logos: pip install -r requirements.txt")
            path = os.path.join(folder, "logo.png")
            Image.open(io.BytesIO(b)).convert("RGBA").save(path)
    note = ""
    lc = logo_colours(path)
    if path.endswith(".png"):
        Image = _pil()
        im = Image.open(path).convert("RGBA")
        im.thumbnail((200, 200))
        px = [im.getpixel((x, y)) for x in range(im.width) for y in range(im.height)]
        clear = sum(1 for p in px if p[3] < 60) / max(1, len(px))
        ink = [p for p in px if p[3] > 128]
        # a light logo is drawn in light ink on a transparent background; a white box behind it doesn't count
        if clear > 0.25 and ink and sum(lum(p[:3]) for p in ink) / len(ink) > 0.75:
            note = "light logo: needs a dark background"
    behind = parse_colour(lg.get("behind", "")) if lg.get("behind") else None
    if behind and lum(behind) < 0.2:
        note = "light logo: needs a dark background"
    return os.path.basename(path), note, lc


def choose(samples, logo_cols):
    """Primary: the logo's main colour where the page uses it too; otherwise the strongest colour on buttons, headings
    and links. Accents: the next clearly different colours used on buttons and links."""
    score = Counter()
    for s in samples:
        c = parse_colour(s["c"])
        if not c or sat(c) < 0.25 or not (0.08 < hls(c)[1] < 0.9):
            continue
        score[c] += s["w"] * ROLE_W.get((s["role"], s["prop"]), 1)
    merged = []  # merge near-identical colours
    for c, w in score.most_common():
        for m in merged:
            if dist(m[0], c) < 30:
                m[1] += w
                break
        else:
            merged.append([c, w])
    top = max((w for _, w in merged), default=1)
    for c, share in logo_cols:  # the logo is the strongest brand signal
        hit = next((m for m in merged if dist(m[0], c) < 45), None)
        if hit:
            hit[1] += top * 3 * share
        else:
            merged.append([c, top * 2.4 * share])
    merged.sort(key=lambda m: -m[1])
    primary = merged[0][0] if merged else (18, 53, 91)

    def usable(c):
        h, l, s_ = hls(c)
        return 0.18 < l < 0.75 and s_ >= 0.35

    def different(c, others):
        return all(min(abs(hls(c)[0] - hls(o)[0]), 1 - abs(hls(c)[0] - hls(o)[0])) > 0.04 or abs(hls(c)[1] - hls(o)[1]) > 0.2 for o in others)

    accents = []
    for c, w in merged[1:]:
        if usable(c) and different(c, [primary] + accents):
            accents.append(c)
        if len(accents) == 2:
            break
    texts = Counter()
    for s in samples:
        c = parse_colour(s["c"])
        if c and s["prop"] == "text" and sat(c) < 0.2 and lum(c) < 0.15:
            texts[c] += s["w"]
    text = texts.most_common(1)[0][0] if texts else (29, 39, 51)
    softs = Counter()
    for s in samples:
        c = parse_colour(s["c"])
        if c and s["prop"] == "bg" and 0.75 < lum(c) < 0.985:
            softs[c] += s["w"]
    soft = softs.most_common(1)[0][0] if softs else (244, 246, 249)
    return primary, accents, text, soft


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def read(url, out_root, name="", browser="", wait_ms=6000):
    if not re.match(r"https?://", url):
        url = "https://" + url
    host = (urllib.parse.urlparse(url).hostname or "").removeprefix("www.")
    if not host:
        raise SystemExit(f"not a website address: {url}")
    folder = os.path.join(out_root, slug(host))
    os.makedirs(folder, exist_ok=True)
    d = sample(url, folder, browser, wait_ms)
    name = name or re.split(r"\s+[|\-–:]\s+", d.get("title") or host)[0].strip()
    logo, logo_note, lc = None, "", []
    for cand in (d.get("logos") or []):
        try:
            logo, logo_note, lc = get_logo(cand, folder)
        except SystemExit:
            raise
        except Exception:
            continue
        if logo and not photographic(os.path.join(folder, logo)):
            break
        logo, logo_note, lc = None, "", []
    primary, accents, text, soft = choose(d["samples"], lc)
    f = d["fonts"]
    hf = first_font(f.get("h1")) or first_font(f.get("h2")) or first_font(f.get("h3")) or first_font(f.get("body"))
    bf = first_font(f.get("p")) or first_font(f.get("body")) or hf
    hfam, hfb, hnote = free_font(hf, bool(SERIF_HINT.search(hf or "")))
    bfam, bfb, bnote = free_font(bf, bool(SERIF_HINT.search(bf or "")))
    p_text = darken_to(primary)
    on_primary = (255, 255, 255) if contrast((255, 255, 255), primary) >= contrast(text, primary) else text
    brand = {
        "name": name, "website": url, "read_on": datetime.date.today().isoformat(),
        "logo": logo, "logo_note": logo_note,
        "colours": {"primary": hex_of(primary), "primary_text": hex_of(p_text), "on_primary": hex_of(on_primary),
                    "accent": hex_of(accents[0]) if accents else None,
                    "accent_2": hex_of(accents[1]) if len(accents) > 1 else None,
                    "text": hex_of(text), "soft_background": hex_of(soft)},
        "logo_colours": [hex_of(c) for c, _ in lc],
        "contrast": {"primary_on_white": round(contrast(primary, (255, 255, 255)), 2),
                     "primary_text_on_white": round(contrast(p_text, (255, 255, 255)), 2),
                     "on_primary": round(contrast(on_primary, primary), 2),
                     "text_on_white": round(contrast(text, (255, 255, 255)), 2)},
        "fonts": {"headings": hfam, "headings_fallback": hfb, "headings_note": hnote, "body": bfam, "body_fallback": bfb,
                  "body_note": bnote,
                  "google_fonts": sorted({x for x in (hf, bf) if x in KNOWN_FREE} | {LICENSED[x.lower()] for x in (hf, bf) if x and x.lower() in LICENSED})},
        "confirmed": False,
    }
    with open(os.path.join(folder, "brand.json"), "w", encoding="utf8") as fh:
        json.dump(brand, fh, indent=1)
    c = brand["colours"]
    css = (":root {\n"
           f"  --brand-primary: {c['primary']};\n  --brand-primary-text: {c['primary_text']};\n"
           f"  --brand-on-primary: {c['on_primary']};\n  --brand-accent: {c['accent'] or c['primary']};\n"
           f"  --brand-accent-2: {c['accent_2'] or c['accent'] or c['primary']};\n"
           f"  --brand-text: {c['text']};\n  --brand-soft: {c['soft_background']};\n"
           f"  --brand-head: '{hfam}', {hfb};\n  --brand-body: '{bfam}', {bfb};\n}}\n")
    with open(os.path.join(folder, "brand.css"), "w", encoding="utf8") as fh:
        fh.write(css)
    return folder, brand


# ---------- preview, for a person to check ----------
def preview(folder, brand, browser):
    e = html.escape
    c = brand["colours"]
    f = brand["fonts"]
    gf = "".join(f"<link rel=stylesheet href='https://fonts.googleapis.com/css2?family={urllib.parse.quote(x)}:wght@400;600;700&display=swap'>" for x in f["google_fonts"])
    logo = f"<img src='{e(brand['logo'])}' style='max-height:46px;max-width:240px'>" if brand["logo"] else f"<b style='font-size:20px'>{e(brand['name'])}</b>"
    dark_logo = bool(brand.get("logo_note"))
    # a light logo sits on the darkest brand colour, whichever that is
    band = min((v for k, v in c.items() if v and k in ("primary", "primary_text", "accent", "accent_2", "text")),
               key=lambda v: lum(parse_colour(v)))
    on_band = "#ffffff" if contrast((255, 255, 255), parse_colour(band)) >= 4.5 else c["text"]
    sw = "".join(f"<div class=sw><div style='background:{v}'></div><b>{e(k.replace('_', ' '))}</b><span>{v}</span></div>"
                 for k, v in c.items() if isinstance(v, str))
    ok = lambda r: "passes" if r >= 4.5 else ("large text only" if r >= 3 else "fails")
    doc = f"""<!doctype html><html lang=en-GB><head><meta charset=utf-8><title>Brand preview: {e(brand['name'])}</title>{gf}<style>
@page {{ size: A4; margin: 12mm; }}
body {{ font-family: '{f['body']}', {f['body_fallback']}; color: {c['text']}; margin: 0; font-size: 10pt; background: #fff; }}
h1, h2, h3 {{ font-family: '{f['headings']}', {f['headings_fallback']}; color: {c['primary_text']}; }}
.top {{ display:flex; align-items:center; justify-content:space-between; padding: 10px 18px; background: {band if dark_logo else '#fff'}; border-bottom: 3px solid {c['primary']}; }}
.top span {{ color: {on_band if dark_logo else '#6b7785'}; font-size: 9pt; }}
.wrap {{ padding: 10px 18px; }}
.sws {{ display:flex; gap:8px; flex-wrap:wrap; }} .sw {{ width: 120px; font-size: 8.5pt; }} .sw div {{ height: 42px; border: 1px solid #ddd; }}
.sw b, .sw span {{ display:block; }}
.btn {{ display:inline-block; background:{c['primary']}; color:{c['on_primary']}; padding:7px 14px; font-weight:600; margin-right:8px; }}
.btn2 {{ display:inline-block; border:1.5px solid {c['primary_text']}; color:{c['primary_text']}; padding:6px 13px; font-weight:600; }}
.card {{ background:{c['soft_background']}; padding:10px 12px; margin:8px 0; border-left: 4px solid {c['accent'] or c['primary']}; }}
.mock {{ border:1px solid #d5dbe2; margin-top: 10px; }}
.fun {{ display:grid; grid-template-columns: repeat(4,1fr); gap:6px; }} .fun div {{ background:{c['soft_background']}; text-align:center; padding:6px; }}
.fun b {{ display:block; font: 600 18pt '{f['headings']}', {f['headings_fallback']}; color:{c['primary_text']}; }}
table {{ font-size: 9pt; border-collapse: collapse; }} td {{ padding: 2px 8px 2px 0; }}
</style></head><body>
<div class=top>{logo}<span>Brand preview</span></div>
<div class=wrap>
<h1>{e(brand['name'])}</h1>
<p>Read from <b>{e(brand['website'])}</b> on {e(brand['read_on'])}. Check these with the brand's owner before using them.</p>
<h2>Colours</h2><div class=sws>{sw}</div>
<table><tr><td>Primary as text on white</td><td>{brand['contrast']['primary_on_white']}:1</td><td>{ok(brand['contrast']['primary_on_white'])}{'' if brand['contrast']['primary_on_white'] >= 4.5 else ': the darker primary text shade is used for text'}</td></tr>
<tr><td>Text on the primary colour</td><td>{brand['contrast']['on_primary']}:1</td><td>{ok(brand['contrast']['on_primary'])}</td></tr>
<tr><td>Body text on white</td><td>{brand['contrast']['text_on_white']}:1</td><td>{ok(brand['contrast']['text_on_white'])}</td></tr></table>
<h2>Fonts</h2><p>Headings: <b>{e(f['headings'])}</b> ({e(f['headings_note'])})<br>Body: <b>{e(f['body'])}</b> ({e(f['body_note'])})</p>
{f"<p><i>{e(brand['logo_note'])}.</i></p>" if brand.get('logo_note') else ''}
<h2>How it looks</h2>
<div class=mock><div class=top>{logo}<span>Sample screen</span></div>
<div class=wrap><h3>Your summary</h3><div class=card><b>A heading on a soft background</b><br>Body text in the brand's text colour, with an accent rule on the left.</div>
<div class=fun><div><b>98</b>Items</div><div><b>13</b>In progress</div><div><b>3</b>Waiting</div><div><b>1</b>Done</div></div>
<p style='margin-top:10px'><span class=btn>Primary button</span><span class=btn2>Secondary</span></p></div></div>
</div></body></html>"""
    page = os.path.join(folder, "preview.html")
    with open(page, "w", encoding="utf8") as fh:
        fh.write(doc)
    uri = "file:///" + os.path.abspath(page).replace("\\", "/").lstrip("/")
    pdf = os.path.join(folder, "preview.pdf")
    png = os.path.join(folder, "preview.png")
    for extra in ([f"--print-to-pdf={pdf}", "--no-pdf-header-footer"], ["--window-size=900,1250", f"--screenshot={png}"]):
        try:
            subprocess.run([browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", *extra, uri],
                           capture_output=True, timeout=90)
        except (subprocess.TimeoutExpired, OSError):
            pass
    return page, pdf, png


def main(argv=None):
    p = argparse.ArgumentParser(prog="brand_reader", description="Read a brand (logo, colours, fonts) from a website.")
    p.add_argument("url", help="the website, e.g. https://www.example.com")
    p.add_argument("--out", default="brand-output", help="folder to write results into (default: ./brand-output)")
    p.add_argument("--name", default="", help="the organisation's name (default: taken from the page title)")
    p.add_argument("--browser", default="", help="path to Edge or Chrome (default: found automatically)")
    p.add_argument("--wait", type=float, default=6, help="seconds to let the page settle before reading (default: 6)")
    p.add_argument("--no-preview", action="store_true", help="skip the HTML/PDF/PNG preview")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    x = p.parse_args(argv)
    browser = find_browser(x.browser)
    folder, brand = read(x.url, x.out, x.name, browser, int(x.wait * 1000))
    print(json.dumps(brand, indent=1))
    if not x.no_preview:
        page, pdf, png = preview(folder, brand, browser)
        print(f"preview: {page}")
    print(f"written to: {os.path.abspath(folder)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
