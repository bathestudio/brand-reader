# Brand reader

Give it a website and it works out the organisation's **logo, colours and fonts**, checks the colours for accessibility, and writes them out as JSON and CSS you can drop into your own screens and documents.

It reads what the browser actually paints, not what the stylesheets say. That matters: most sites load dozens of colours they never show. Brand reader opens the page in a real (headless) browser, looks at the parts that carry a brand (buttons, headings, links, the header, coloured bands), weights them by size, and lets the logo decide which colour is primary.

## Example

```
python brand_reader.py https://www.gov.uk --out brand-output
```

writes `brand-output/gov-uk/` containing:

| File | What it is |
|---|---|
| `brand.json` | colours, fonts, logo file, contrast ratios |
| `brand.css` | the same as CSS variables |
| `logo.svg` or `logo.png` | the logo, where one was found |
| `site.png` | a screenshot of the page as read |
| `preview.html`, `preview.pdf`, `preview.png` | a one-page preview for a person to check |
| `sample.json` | the raw colour samples, for debugging |

`brand.css` for gov.uk:

```css
:root {
  --brand-primary: #1d70b8;
  --brand-primary-text: #1d70b8;
  --brand-on-primary: #ffffff;
  --brand-accent: #1d70b8;
  --brand-accent-2: #1d70b8;
  --brand-text: #0b0c0c;
  --brand-soft: #f4f6f9;
  --brand-head: 'GDS Transport', Arial, sans-serif;
  --brand-body: 'GDS Transport', Arial, sans-serif;
}
```

## What you need

- **Python 3.9 or later**
- **Node.js 22 or later** (it uses Node's built-in WebSocket; no npm packages)
- **Microsoft Edge or Google Chrome** (or Chromium). Found automatically on Windows, macOS and Linux; otherwise pass `--browser PATH` or set `BRAND_READER_BROWSER`.
- **Pillow** for logos that are images rather than SVG: `pip install -r requirements.txt`

## Options

```
python brand_reader.py URL [--out FOLDER] [--name "Organisation name"] [--browser PATH] [--wait SECONDS] [--no-preview]
```

- `--out`: where to write results (default `./brand-output`). Each site gets its own subfolder.
- `--name`: the organisation's name; otherwise taken from the page title.
- `--wait`: seconds to let the page settle before reading (default 6). Raise it for slow sites.
- `--no-preview`: skip the HTML/PDF/PNG preview.

In a container running as root, set `BRAND_READER_NO_SANDBOX=1`.

## How it chooses

1. **Samples** every visible element in the top two screens of the home page: background, text and button-border colours, weighted by area or amount of text and by role (buttons and headings count most). Cookie banners and photos are ignored.
2. **Logo**: the best image or SVG near the top whose markup mentions "logo", or the first one in the header. Photographs are rejected. Its colours are read (SVG fills, or quantised pixels).
3. **Primary**: the strongest colour on the page, with a strong boost for colours that are also in the logo. **Accents**: up to two more that are clearly different. **Text** and **soft background**: the commonest dark neutral text and light background.
4. **Contrast** (WCAG 2.2 AA, 4.5:1): if the primary is too light to read as text on white, a darker shade of the same hue is given as `primary_text`. `on_primary` is white or the text colour, whichever reads better.
5. **Fonts**: from the rendered headings and paragraphs. Free Google fonts are noted; common licensed fonts (Proxima Nova, Gotham, Museo Sans and so on) get a close free substitute in the fallback stack.

`brand.json` has `"confirmed": false`. The intent is that someone checks the preview before the brand is used anywhere that matters.

## Limits

- It reads the home page only, at desktop width.
- The primary colour is a judgement. For python.org it picks the yellow of the logo rather than the blue; the blue comes out as an accent. Check the preview.
- Licensed fonts are named but never downloaded; you need your own licence to use them.
- Some sites block headless browsers or show a challenge page. Then you'll get that page's colours.

## What it fetches

Only the public web page you give it, plus whatever that page itself loads (as any browser would), and the logo file. It runs the browser with a fresh, temporary profile that is deleted afterwards, so none of your own browsing data, cookies or sign-ins are used. Nothing is sent anywhere else: no analytics, no third-party API. The preview page links to Google Fonts when the brand uses a Google font.

Please respect the sites you read: brand reader is for reading a brand you have a reason to use, such as a client's or partner's, and the colours and logo still belong to their owner.

## Licence

MIT. See [LICENSE](LICENSE).
