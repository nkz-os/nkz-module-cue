import { afterEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { shownFailure } from './failure';

afterEach(() => vi.restoreAllMocks());

describe('shownFailure', () => {
  it('shows the translated text, never what the server answered', () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    expect(shownFailure({ error: 'Not Found' }, 'No se pudo cargar', 'load')).toBe('No se pudo cargar');
    expect(shownFailure(new Error('Internal Server Error'), 'No se pudo exportar', 'export')).toBe('No se pudo exportar');
    expect(shownFailure(undefined, 'x', 'load')).toBe('x');
  });

  it('keeps what the server answered in the console', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const answer = { error: 'Not Found' };
    shownFailure(answer, 'No se pudo cargar', 'campaign logbook not loaded');
    expect(warn).toHaveBeenCalledWith('[cue] campaign logbook not loaded', answer);
  });
});

describe('screens that read from the server', () => {
  const dir = join(dirname(fileURLToPath(import.meta.url)), '..', 'components');
  const source = (name: string) => readFileSync(join(dir, name), 'utf8');

  it.each([
    ['CuadernoCampanyaPanel.tsx', 2], ['CatalogoPanel.tsx', 2], ['ExplotacionList.tsx', 1],
    ['GestorDashboard.tsx', 1], ['GestorFarmSelector.tsx', 1],
  ])('%s puts no server text on the screen when a read fails', (name, reads) => {
    const text = source(name);
    expect(text).not.toMatch(/set\w*Error\([^)\n]*err\??\.(error|message)/);
    expect(text.match(/shownFailure\(/g)).toHaveLength(reads);
  });

  it('MaestrosPanel.tsx: the list that fails to load says so in its own words', () => {
    expect(source('MaestrosPanel.tsx')).toMatch(/shownFailure\(err, (t|tRef\.current)\('masters\.loadError'\)/);
  });

  it('DeclarationFlow.tsx: each list that fails to load says so in its own words, never the server text', () => {
    const text = source('DeclarationFlow.tsx');
    expect(text).not.toMatch(/set\w*Error\([^)\n]*err\??\.(error|message)/);
    for (const key of ['flow.parcel.loadError', 'flow.farm.loadError', 'flow.declaration.loadError', 'declaration.enclosuresLoadError']) {
      expect(text).toContain(`t('${key}'), '`);
    }
    // The failure text is taken through a ref: a change of language does not read again.
    expect(text).toContain('}, [key, tick, what]);');
  });

  it.each([
    ['ExplotacionList.tsx', '[searchNombre, searchMunicipio, showDeleted, refreshKey]'],
  ])('%s does not ask the server again when the language changes', (name, deps) => {
    expect(source(name)).toContain(`}, ${deps});`);
  });
});

describe('texts shown when a read fails', () => {
  const locales = join(dirname(fileURLToPath(import.meta.url)), '..', 'locales');
  const texts = (lang: string) => JSON.parse(readFileSync(join(locales, `${lang}.json`), 'utf8'));
  const keys = [
    'catalog.fertiliserSearchError', 'catalog.ropoSearchError', 'declaration.enclosuresLoadError', 'farmList.loadError',
    'flow.parcel.loadError', 'flow.farm.loadError', 'flow.declaration.loadError',
    'manager.farmsLoadError', 'manager.submissionsLoadError', 'masters.loadError', 'notebook.exportError', 'notebook.loadError',
  ];

  it.each(keys)('%s tells the user to try again later, in both languages', (key) => {
    const at = (lang: string) => key.split('.').reduce<any>((node, part) => node?.[part], texts(lang));
    expect(at('es')).toMatch(/inténtelo más tarde$/);
    expect(at('en')).toMatch(/try again later$/);
  });
});
