// @vitest-environment jsdom
import React, { useState } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({
  catalogosApi: { compacto: vi.fn(), usados: vi.fn(), productoRopo: vi.fn() },
  directApi: { create: vi.fn() },
}));
vi.mock('@nekazari/sdk', () => {
  const translation = { t: (k: string) => k };
  return { useTranslation: () => translation, useAuth: () => ({ hasAnyRole: () => false }) };
});
vi.mock('../services/cueApi', () => ({ ...api, registroApi: {}, maestrosApi: {}, getGestorTargetTenant: () => null }));

const CATALOGUE = { formato: 1, version: 'v1', fecha_mapa: '2026-12-11', fuente: 'MAPA', productos: [
  ['ES-00001', 'PRODUCTO A', null, 'autorizado', null, null], ['12345', 'PRODUCTO B', null, 'autorizado', null, null]] };
const OPTIONS = { instalaciones: [], explotaciones: [{ id: 'urn:f', nombre: 'Explotacion Ejemplo' }], cultivos: [] };
const MASTERS: any = { applicators: { state: 'ready', items: [{ id: 7, nombre: 'Ana', activo: true }] }, equipment: { state: 'ready', items: [] } };

let root: Root;
let host: HTMLDivElement;
const el = <T extends HTMLElement>(id: string) => host.querySelector<T>(`[id="${id}"]`)!;
const settle = () => act(async () => { for (let i = 0; i < 4; i += 1) await new Promise((r) => setTimeout(r, 10)); });
async function put(id: string, value: string) {
  await act(async () => {
    el(id).focus();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(el(id), value);
    el(id).dispatchEvent(new Event('input', { bubbles: true }));
  });
}
async function press(text: string) {
  const target = [...host.querySelectorAll<HTMLElement>('button, [role=option]')].find((b) => b.textContent!.includes(text))!;
  await act(async () => { target.click(); });
  await settle();
}
const groups = () => [...host.querySelectorAll('[role=listbox] [role=group]')].map((g) => g.getAttribute('aria-label')!.split('.').pop());

async function open() {
  const { DirectRecordForm } = await import('./DirectRecords');
  const { emptyDirectForm } = await import('../lib/registro');
  const Page = () => {
    const [form, setForm] = useState<any>({ ...emptyDirectForm('semilla', 'k'), dia: '2026-12-14', explotacion_id: 'urn:f', dosis: '2,5',
      cantidad_tratada: '3', lote: 'L-1', cultivo_nombre: 'trigo', aplicador_id: '7' });
    return <DirectRecordForm options={OPTIONS} form={form} setForm={setForm} masters={MASTERS} onOpenMasters={() => {}} onSaved={() => {}} onClose={() => {}} />;
  };
  await act(async () => { root.render(<Page />); });
  await settle();
}

beforeEach(() => {
  (globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
  vi.resetModules();  // the catalogue is shared by the whole page: each test starts without it
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  api.catalogosApi.compacto.mockReset().mockResolvedValue(CATALOGUE);
  api.catalogosApi.usados.mockReset().mockResolvedValue({ productos: [{ numero: '12345', nombre: 'Producto B', ultimo_dia: '2026-12-01' }] });
  api.directApi.create.mockReset().mockResolvedValue({});
  host = document.body.appendChild(document.createElement('div'));
  root = createRoot(host);
});
afterEach(async () => { await act(async () => root.unmount()); host.remove(); vi.restoreAllMocks(); });

describe('the product of a record made in cue', () => {
  it('is chosen from the catalogue, the used first, and saved with its number', async () => {
    await open();
    await put('direct-producto', 'producto');
    expect(groups()).toEqual(['used', 'authorised']);
    await press('ES-00001');
    await press('registro.direct.save');
    expect(api.directApi.create).toHaveBeenCalledWith(expect.objectContaining({ producto: 'PRODUCTO A', numero_registro: 'ES-00001' }));
  });

  it('typed by hand still needs a number, and without the catalogue it can be given', async () => {
    api.catalogosApi.compacto.mockRejectedValue({ error: 'catalogo_vacio' });
    await open();
    expect(host.textContent).toContain('productPicker.failed');
    await put('direct-producto', 'Casero');
    await press('registro.direct.save');
    expect(api.directApi.create).not.toHaveBeenCalled();
    expect(host.textContent).toContain('registro.direct.field.numero_registro');
    await put('direct-producto-number', 'FR-1');
    await press('registro.direct.save');
    expect(api.directApi.create).toHaveBeenCalledWith(expect.objectContaining({ producto: 'Casero', numero_registro: 'FR-1' }));
  });
});
