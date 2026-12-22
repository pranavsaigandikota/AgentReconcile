# AgentReconcile website

A single static landing page with no framework. `build.mjs` wraps `src/pages/index.html` with the shared head (SEO, social cards, structured data), nav and footer, and writes plain HTML to `dist/`.

```bash
npm run serve            # build + http://localhost:4321
npm run build            # dist/ only
```

## Settings

Three environment variables control where the buttons go:

| Variable | Used for | When empty |
| --- | --- | --- |
| `PRODUCT_URL` | "Try it" and "Try AgentReconcile" buttons, pointing at your hosted dashboard | Buttons scroll to **Get started** |
| `GITHUB_URL` | GitHub links, the `git clone` step, the AWS guide link | Links show "soon" and the clone step is hidden |
| `SITE_URL` | Canonical URL, sitemap, social card | Placeholder domain |

```powershell
$env:SITE_URL="https://your-domain.com"
$env:PRODUCT_URL="https://app.your-domain.com"
$env:GITHUB_URL="https://github.com/you/agentreconcile"
npm run build
```

Deploy `dist/` to any static host (Cloudflare Pages, Netlify, Vercel). Build command `node build.mjs`, output directory `dist`.

## Files

- `src/pages/index.html`: the page.
- `src/assets/product.webp`: screenshot of the real dashboard. Replace it whenever the product UI changes.
- `tools/make_images.py`: regenerates the social card (`og.png`) and app icon.
- `tools/screenshots.mjs`: captures desktop and mobile screenshots with local Edge (`npm i -D playwright-core`).
