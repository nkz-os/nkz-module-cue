// The host's stylesheet has a hash in its name, so a fixed address to it stops working when the CSS changes.
// The address of the host page does not: its <link> tags say which stylesheets are in use today.

const TIMEOUT_MS = 30_000;

async function get(url, fetchFn) {
  const res = await fetchFn(url, { signal: AbortSignal.timeout(TIMEOUT_MS) });
  if (!res.ok) throw new Error(`fetching host css failed: HTTP ${res.status} (${new URL(url).pathname})`);
  return { text: await res.text(), html: /text\/html/i.test(res.headers.get('content-type') ?? '') };
}

/** Addresses of the stylesheets a page links from its own origin (fonts and other third parties are left out). */
export function stylesheetLinks(html, pageUrl) {
  const tags = html.replace(/<!--[\s\S]*?-->/g, '').match(/<link\b[^>]*>/gi) ?? [];
  const attr = (tag, name) =>
    tag.match(new RegExp(`\\s${name}\\s*=\\s*(?:"([^"]*)"|'([^']*)'|([^\\s>]+))`, 'i'))?.slice(1).find(Boolean);
  return tags
    .filter(tag => (attr(tag, 'rel') ?? '').toLowerCase().split(/\s+/).includes('stylesheet'))
    .map(tag => attr(tag, 'href'))
    .filter(Boolean)
    .map(href => new URL(href, pageUrl))
    .filter(url => url.origin === new URL(pageUrl).origin)
    .map(url => url.href);
}

/** CSS of the host, from the address of its page or of one stylesheet. Never returns a partial answer. */
export async function loadHostCss(url, fetchFn = fetch) {
  const first = await get(url, fetchFn);
  if (!first.html) return first.text;
  const links = stylesheetLinks(first.text, url);
  if (!links.length) throw new Error('the host page links no stylesheet of its own');
  const sheets = await Promise.all(links.map(link => get(link, fetchFn)));
  if (sheets.some(s => s.html)) throw new Error('a stylesheet link of the host page is not a stylesheet');
  return sheets.map(s => s.text).join('\n');
}
