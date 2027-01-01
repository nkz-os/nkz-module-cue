// @vitest-environment jsdom
import React from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ create: vi.fn(), update: vi.fn() }));
vi.mock('@nekazari/sdk', () => {
  const translation = { t: (k: string) => k };
  return { useTranslation: () => translation };
});
vi.mock('../services/cueApi', () => ({ recintosApi: { create: h.create, update: h.update } }));

const { RecintoForm } = await import('./RecintoForm');
let root: Root;
let host: HTMLDivElement;
const settle = () => act(async () => { for (let i = 0; i < 3; i += 1) await new Promise((r) => setTimeout(r, 5)); });
const area = () => host.querySelector<HTMLInputElement>('input[step="0.01"]')!;
async function typeArea(value: string, badInput = false) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(area(), value);
    Object.defineProperty(area(), 'validity', { configurable: true, value: { badInput } });
    area().dispatchEvent(new Event('input', { bubbles: true }));
  });
}
async function send() {
  await act(async () => { host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); });
  await settle();
}
beforeEach(async () => {
  host = document.createElement('div'); document.body.appendChild(host); root = createRoot(host);
  h.create.mockReset(); h.update.mockReset();
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  await act(async () => { root.render(React.createElement(RecintoForm, { declaracionId: 'd1', onSaved: () => {} })); });
});
afterEach(() => { act(() => root.unmount()); host.remove(); vi.restoreAllMocks(); });

describe('RecintoForm («Advanced») and the area', () => {
  it('refuses 0 and an area the browser cannot read, instead of sending them', async () => {
    await typeArea('0');
    await send();
    expect(host.textContent).toContain('flow.areaInvalid');
    await typeArea('', true); // «1,5» in a field that only reads «1.5»: the browser gives nothing
    await send();
    expect(host.textContent).toContain('flow.areaInvalid');
    expect(h.create).not.toHaveBeenCalled();
  });

  it('never shows the backend code: the area answer in words, anything else as the general failure', async () => {
    h.create.mockRejectedValueOnce({ error: 'area_invalid' }).mockRejectedValueOnce({ error: 'broker_unavailable' });
    await typeArea('1.5');
    await send();
    expect(host.textContent).toContain('flow.areaInvalid');
    expect(host.textContent).not.toContain('area_invalid');
    await send();
    expect(host.textContent).toContain('enclosures.saveError');
    expect(host.textContent).not.toContain('broker_unavailable');
  });
});
