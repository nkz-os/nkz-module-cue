/** The header, the submission block and the signature widget take every text from the locale files. */
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import es from '../locales/es.json';
import en from '../locales/en.json';

const here = dirname(fileURLToPath(import.meta.url));
const source = (name: string) => readFileSync(join(here, '..', 'components', name), 'utf8');
const lookup = (dict: unknown, key: string) =>
  key.split('.').reduce<any>((node, part) => node?.[part], dict);
const keysIn = (text: string) => [...text.matchAll(/\bt\('([a-zA-Z]+(?:\.[a-zA-Z0-9]+)+)'/g)].map((m) => m[1]);

describe('panel texts', () => {
  const files = ['CUEMainPanel.tsx', 'FirmaWidget.tsx'];

  it.each(files)('%s: every text key exists in Spanish and English', (name) => {
    const keys = keysIn(source(name));
    expect(keys.length).toBeGreaterThan(0);
    for (const key of keys) {
      expect(typeof lookup(es, key), `es ${key}`).toBe('string');
      expect(typeof lookup(en, key), `en ${key}`).toBe('string');
    }
  });

  it('the signature widget carries no text of its own', () => {
    expect(source('FirmaWidget.tsx')).not.toMatch(/'[^'\n]*[áéíóúñ¿][^'\n]*'/);
  });

  it('the submission block carries no text of its own', () => {
    const panel = source('CUEMainPanel.tsx');
    const block = panel.slice(panel.indexOf('// Submit section'));
    expect(block.length).toBeGreaterThan(500);
    expect(block).not.toMatch(/'[^'\n]*(Enviar|Enviando|Enviado|Comunidad|Certificado)[^'\n]*'/);
  });

  it('Spanish and English name the same signature and submission keys', () => {
    for (const section of ['signature', 'submit'] as const) {
      expect(Object.keys((en as any)[section]).sort()).toEqual(Object.keys((es as any)[section]).sort());
    }
  });
});
