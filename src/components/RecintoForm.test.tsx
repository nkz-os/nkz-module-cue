import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';

vi.mock('@nekazari/sdk', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('../services/cueApi', () => ({ recintosApi: {} }));

const { RecintoForm } = await import('./RecintoForm');

const areaInput = (recinto: any): string => {
  const html = renderToStaticMarkup(React.createElement(RecintoForm, { declaracionId: 'd1', onSaved: () => {}, recinto }));
  const input = html.match(/<input[^>]*step="0.01"[^>]*>/);
  if (!input) throw new Error('no area field');
  const value = input[0].match(/value="([^"]*)"/);
  return value ? value[1] : '';
};

describe('RecintoForm area', () => {
  it('starts from the area of the read view', () => {
    expect(areaInput({ id: 'r1', superficie_admisible_ha: 1.5, eligibleArea: 1.5 })).toBe('1.5');
  });
  it('starts empty for an old false zero, so an edit is not refused', () => {
    expect(areaInput({ id: 'r1', superficie_admisible_ha: null, eligibleArea: { value: 0, unitCode: 'HAR' } })).toBe('');
  });
});
