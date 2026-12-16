import { describe, expect, it } from 'vitest';
import { loadHostCss } from './host-css.mjs';

const PAGE = `<!doctype html><head>
  <link rel="stylesheet" href="/vendor/widgets.css">
  <link href="https://fonts.example.net/inter.css" rel="stylesheet">
  <link rel="preload" href="/assets/other.css">
  <!-- <link rel="stylesheet" href="/assets/old.css"> -->
  <link rel="stylesheet" crossorigin href="/assets/style-abc123.css">
</head>`;

const server = routes => async url => {
  const hit = routes[url];
  return new Response(hit?.body ?? 'no', {
    status: hit?.status ?? (hit ? 200 : 404),
    headers: { 'content-type': hit?.type ?? 'text/css' },
  });
};
const page = { 'https://host.example.com/': { body: PAGE, type: 'text/html; charset=utf-8' } };

describe('loadHostCss', () => {
  it('reads the stylesheets the page links today, only those of the host', async () => {
    const css = await loadHostCss(
      'https://host.example.com/',
      server({
        ...page,
        'https://host.example.com/vendor/widgets.css': { body: '.widget{}' },
        'https://host.example.com/assets/style-abc123.css': { body: '.flex{}' },
      }),
    );
    expect(css).toBe('.widget{}\n.flex{}');
  });

  it('takes a stylesheet address as it is', async () => {
    const url = 'https://host.example.com/a.css';
    expect(await loadHostCss(url, server({ [url]: { body: '.flex{}' } }))).toBe('.flex{}');
  });

  it('fails when a linked stylesheet is missing', async () => {
    await expect(loadHostCss('https://host.example.com/', server(page))).rejects.toThrow('HTTP 404');
  });

  it('fails when a stylesheet link answers with a page', async () => {
    const html = { body: PAGE, type: 'text/html' };
    await expect(
      loadHostCss(
        'https://host.example.com/',
        server({
          ...page,
          'https://host.example.com/vendor/widgets.css': html,
          'https://host.example.com/assets/style-abc123.css': html,
        }),
      ),
    ).rejects.toThrow('not a stylesheet');
  });

  it('fails when the page links none', async () => {
    const url = 'https://host.example.com/';
    await expect(
      loadHostCss(url, server({ [url]: { body: '<html></html>', type: 'text/html' } })),
    ).rejects.toThrow('no stylesheet');
  });
});
