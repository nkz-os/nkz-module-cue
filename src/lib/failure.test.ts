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

describe('campaign logbook panel', () => {
  const panel = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'components', 'CuadernoCampanyaPanel.tsx'), 'utf8');

  it('puts no server text on the screen when loading or exporting fails', () => {
    expect(panel).not.toMatch(/setError\([^)]*err\??\.(error|message)/);
    expect(panel.match(/setError\(shownFailure\(/g)).toHaveLength(2);
  });
});
