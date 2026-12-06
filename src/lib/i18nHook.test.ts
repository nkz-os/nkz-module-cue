import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

// The host shares one i18n instance through @nekazari/sdk. A component that imports the hook from
// react-i18next gets the module's own bundled copy, which has no instance: it shows the bare keys.
function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.(ts|tsx)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : [];
  });
}

describe('translation hook', () => {
  it('no source imports react-i18next directly', () => {
    const offenders = sources(join(__dirname, '..')).filter((f) => /from ['"]react-i18next['"]/.test(readFileSync(f, 'utf8')));
    expect(offenders).toEqual([]);
  });
});
