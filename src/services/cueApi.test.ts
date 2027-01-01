// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@nekazari/sdk', () => ({}));
const { cuePost, cuePut } = await import('./cueApi');

const answer = (status: number, body: string | null, type = 'application/json') =>
  vi.fn(() => Promise.resolve(new Response(body, { status, headers: body === null ? {} : { 'Content-Type': type } })));

beforeEach(() => { (window as any).__ENV__ = { VITE_API_URL: 'http://api.test' }; });
afterEach(() => { vi.unstubAllGlobals(); });

describe.each([['cuePost', cuePost], ['cuePut', cuePut]] as const)('%s', (_name, call) => {
  it('gives the module\'s JSON answer', async () => {
    vi.stubGlobal('fetch', answer(201, '{"id":"urn:ngsi-ld:SigpacEnclosure:acme:x"}'));
    await expect(call('/recintos', {})).resolves.toEqual({ id: 'urn:ngsi-ld:SigpacEnclosure:acme:x' });
  });

  it('takes a 204 as done, with nothing in it', async () => {
    vi.stubGlobal('fetch', answer(204, null));
    await expect(call('/recintos', {})).resolves.toEqual({});
  });

  it.each([
    ['an empty 200', 200, ''],
    ['a page that is not the module', 200, '<!doctype html><title>login</title>'],
  ])('refuses %s: it is never taken for a save', async (_label, status, body) => {
    vi.stubGlobal('fetch', answer(status, body, 'text/html'));
    await expect(call('/recintos', {})).rejects.toEqual({ error: 'invalid_response', status });
  });

  it('passes on the module\'s error, or the status when it has no JSON', async () => {
    vi.stubGlobal('fetch', answer(409, '{"error":"id_conflict"}'));
    await expect(call('/recintos', {})).rejects.toEqual({ error: 'id_conflict' });
    vi.stubGlobal('fetch', answer(502, '<html>bad gateway</html>', 'text/html'));
    await expect(call('/recintos', {})).rejects.toEqual({ error: 'HTTP 502' });
  });
});
