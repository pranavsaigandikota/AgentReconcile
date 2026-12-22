import { cp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";

// Your real domain. Canonical URLs, the sitemap and social cards use it.
const SITE_URL = (process.env.SITE_URL ?? "https://agentreconcile.example").replace(/\/$/, "");
// Where "Try AgentReconcile" sends people: your hosted dashboard. Empty = scroll to Get started.
const PRODUCT_URL = process.env.PRODUCT_URL ?? "";
// Public repository. Empty = GitHub buttons render as "soon" and the clone step is hidden.
const GITHUB_URL = (process.env.GITHUB_URL ?? "").replace(/\/$/, "");

const SRC = "src";
const OUT = "dist";

const escape = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

const tryLink = (label, cls) =>
  PRODUCT_URL ? `<a class="${cls}" href="${PRODUCT_URL}" rel="noopener">${label}</a>` : `<a class="${cls}" href="#start">${label}</a>`;

const githubLink = (label, cls, path = "") =>
  GITHUB_URL
    ? `<a class="${cls}" href="${GITHUB_URL}${path}" rel="noopener">${label}</a>`
    : `<span class="${cls} is-soon" aria-disabled="true">${label}<small>soon</small></span>`;

function jsonLd(meta) {
  return JSON.stringify({
    "@context": "https://schema.org",
    "@graph": [
      { "@type": "WebSite", "@id": `${SITE_URL}/#website`, url: `${SITE_URL}/`, name: "AgentReconcile" },
      {
        "@type": "SoftwareApplication",
        name: "AgentReconcile",
        url: `${SITE_URL}/`,
        description: meta.description,
        applicationCategory: "DeveloperApplication",
        operatingSystem: "Linux, macOS, Windows (Docker)",
        softwareVersion: "0.3.0",
        license: "https://www.apache.org/licenses/LICENSE-2.0",
        offers: { "@type": "Offer", price: "0", priceCurrency: "USD" },
        author: { "@type": "Person", name: "Pranavsai Gandikota" },
        ...(GITHUB_URL ? { sameAs: GITHUB_URL } : {}),
      },
    ],
  });
}

function layout(meta, body) {
  const url = `${SITE_URL}${meta.path}`;
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>${escape(meta.title)}</title>
<meta name="description" content="${escape(meta.description)}">
<link rel="canonical" href="${url}">
<meta name="robots" content="${meta.noindex ? "noindex" : "index, follow, max-image-preview:large"}">
<meta name="theme-color" content="#000000">
<meta name="color-scheme" content="dark">
<link rel="icon" href="/assets/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/assets/icon-512.png">
<link rel="manifest" href="/manifest.webmanifest">
<meta property="og:type" content="website">
<meta property="og:site_name" content="AgentReconcile">
<meta property="og:url" content="${url}">
<meta property="og:title" content="${escape(meta.ogTitle ?? meta.title)}">
<meta property="og:description" content="${escape(meta.ogDescription ?? meta.description)}">
<meta property="og:image" content="${SITE_URL}/assets/og.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="${escape(meta.ogTitle ?? meta.title)}">
<meta name="twitter:description" content="${escape(meta.ogDescription ?? meta.description)}">
<meta name="twitter:image" content="${SITE_URL}/assets/og.png">
<link rel="preload" as="image" href="/assets/product.webp">
<link rel="stylesheet" href="/assets/styles.css">
<script type="application/ld+json">${jsonLd(meta)}</script>
</head>
<body>
<header class="nav">
  <div class="nav-inner">
    <a class="brand" href="/" aria-label="AgentReconcile home"><img src="/assets/favicon.svg" alt="" width="22" height="22"><span>AgentReconcile</span></a>
    <nav class="nav-links" aria-label="Primary"><a href="/#features">Features</a><a href="/#adopt">How it works</a><a href="/#start">Get started</a>${githubLink("GitHub", "")}</nav>
    ${tryLink("Try it", "btn btn-sm btn-primary")}
  </div>
</header>
<main>
${body}
</main>
<footer class="footer">
  <div class="wrap footer-inner">
    <a class="brand" href="/"><img src="/assets/favicon.svg" alt="" width="18" height="18"><span>AgentReconcile</span></a>
    <span>Built by Pranavsai Gandikota · Apache 2.0</span>
    ${githubLink("GitHub", "footer-link")}
  </div>
</footer>
<script src="/assets/main.js" defer></script>
</body>
</html>
`;
}

function render(raw, file) {
  const match = raw.match(/^<!--(\{[\s\S]*?\})-->\s*/);
  if (!match) throw new Error(`${file} is missing its metadata comment`);
  const meta = { path: "/", ...JSON.parse(match[1]) };
  const body = raw
    .slice(match[0].length)
    .replace(/\{\{try:([^}]+)\}\}/g, (_, label) => tryLink(label, "btn btn-primary"))
    .replace(/\{\{github:([^}|]+)(?:\|([^}]*))?\}\}/g, (_, label, path) => githubLink(label, "btn btn-ghost", path ?? ""))
    .replace(/\{\{#github\}\}([\s\S]*?)\{\{\/github\}\}/g, (_, inner) => (GITHUB_URL ? inner : ""))
    .replaceAll("{{repo}}", GITHUB_URL);
  return layout(meta, body);
}

await rm(OUT, { recursive: true, force: true });
await mkdir(OUT, { recursive: true });
await cp(join(SRC, "assets"), join(OUT, "assets"), { recursive: true });
await cp(join(SRC, "static"), OUT, { recursive: true });

for (const file of ["index.html", "404.html"]) {
  await writeFile(join(OUT, file), render(await readFile(join(SRC, "pages", file), "utf8"), file));
}

await writeFile(
  join(OUT, "sitemap.xml"),
  `<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>${SITE_URL}/</loc><lastmod>${new Date().toISOString().slice(0, 10)}</lastmod></url>
</urlset>
`,
);

await writeFile(
  join(OUT, "robots.txt"),
  `# Search engines and AI assistants are welcome to read and cite this site.
User-agent: *
Allow: /

User-agent: GPTBot
Allow: /

User-agent: OAI-SearchBot
Allow: /

User-agent: ClaudeBot
Allow: /

User-agent: PerplexityBot
Allow: /

Sitemap: ${SITE_URL}/sitemap.xml
`,
);

const llms = join(OUT, "llms.txt");
await writeFile(llms, (await readFile(llms, "utf8")).replaceAll("{{site}}", SITE_URL).replaceAll("{{repo}}", GITHUB_URL || "not yet published"));

console.log(`Built for ${SITE_URL} · try → ${PRODUCT_URL || "#start"} · repo → ${GITHUB_URL || "(none)"}`);
