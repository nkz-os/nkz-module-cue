// @vitest-environment jsdom
import React from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ submit: vi.fn(), firma: vi.fn(), list: vi.fn() }));
vi.mock('@nekazari/sdk', () => {
  const translation = { t: (k: string) => k };
  return { useTranslation: () => translation, useViewerOptional: () => null };
});
vi.mock('@nekazari/viewer-kit', () => ({ SlotShell: ({ children }: any) => React.createElement('div', null, children) }));
const stub = (name: string) => ({ [name]: () => React.createElement('div', null, name) });
vi.mock('./CuadernoCampanyaPanel', () => stub('CuadernoCampanyaPanel'));
vi.mock('./RegistroFitosanitarioPanel', () => stub('RegistroFitosanitarioPanel'));
vi.mock('./MaestrosPanel', () => stub('MaestrosPanel'));
vi.mock('./ExplotacionList', () => stub('ExplotacionList'));
vi.mock('./ExplotacionForm', () => stub('ExplotacionForm'));
vi.mock('./CatalogoPanel', () => stub('CatalogoPanel'));
vi.mock('./DeclarationFlow', () => stub('DeclarationFlow'));
vi.mock('./GestorFarmSelector', () => stub('GestorFarmSelector'));
vi.mock('../services/cueApi', () => {
  const ok = () => Promise.resolve([]);
  return {
    explotacionesApi: { list: ok },
    firmaApi: { upload: h.firma, purgeCert: () => Promise.resolve() },
    submissionsApi: { submit: h.submit },
    catalogosApi: { endpointsAutonomicos: ok },
    autorizacionesApi: { list: ok },
    gestorApi: { tenants: ok, submissions: ok },
    setGestorTargetTenant: () => {}, getGestorTargetTenant: () => null, currentScope: () => 'acme|u1|',
    accountScope: () => 'acme|u1', managingOther: () => false, onScopeChange: () => () => {},
  };
});

const { CUEMainPanel } = await import('./CUEMainPanel');
const { GestorDashboard } = await import('./GestorDashboard');
const { SUBMISSION_ENABLED } = await import('../lib/features');

let root: Root;
let host: HTMLDivElement;
const settle = () => act(async () => { for (let i = 0; i < 4; i += 1) await new Promise((r) => setTimeout(r, 5)); });
beforeEach(() => { host = document.createElement('div'); document.body.appendChild(host); root = createRoot(host); });
afterEach(() => { act(() => root.unmount()); host.remove(); vi.restoreAllMocks(); });

describe('sending to the administration, while it is off', () => {
  it('is off in one place', () => {
    expect(SUBMISSION_ENABLED).toBe(false);
  });

  it('shows the block once, greyed, with the note, and asks for no farm and no certificate', async () => {
    await act(async () => { root.render(React.createElement(CUEMainPanel)); });
    await settle();
    const block = host.querySelector('[data-testid="submit-off"]')!;
    expect(block).toBeTruthy();
    expect(host.querySelectorAll('[data-testid="submit-off"]').length).toBe(1);
    expect(block.textContent).toContain('submit.unavailable');
    expect(host.querySelector('input[type="file"]')).toBeNull();
    expect(host.querySelector('input[type="password"]')).toBeNull();
    expect([...host.querySelectorAll('option')].some((o) => o.textContent === 'submit.selectFarmPlaceholder')).toBe(false);
    const button = [...block.querySelectorAll('button')].find((b) => b.textContent === 'submit.send')!;
    expect(button.disabled).toBe(true);
    await act(async () => { button.click(); });
    expect(h.submit).not.toHaveBeenCalled();
    expect(h.firma).not.toHaveBeenCalled();
  });

  it('is only under the notebook tab', async () => {
    await act(async () => { root.render(React.createElement(CUEMainPanel)); });
    await settle();
    const other = [...host.querySelectorAll('nav button')].find((b) => b.textContent === 'nav.maestros')!;
    await act(async () => { (other as HTMLButtonElement).click(); });
    expect(host.querySelector('[data-testid="submit-off"]')).toBeNull();
    expect(host.querySelector('input[type="file"]')).toBeNull();
  });

  it('says it in the manager\'s empty list of submissions, so it does not look like a fault', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve([]) })));
    await act(async () => { root.render(React.createElement(GestorDashboard, { onSelectFarm: () => {} } as any)); });
    await settle();
    expect(host.textContent).toContain('manager.noSubmissions');
    expect(host.textContent).toContain('submit.unavailable');
    vi.unstubAllGlobals();
  });
});
