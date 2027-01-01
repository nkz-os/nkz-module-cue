// @vitest-environment jsdom
import React from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { act } from 'react-dom/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const PARCEL = 'urn:ngsi-ld:AgriParcel:7b1f2c34-0a1d-4c55-9e1e-2f3a4b5c6d7e';
const FARM = 'urn:ngsi-ld:AgriFarm:current:1767225600000';
const DECL = { id: 'urn:ngsi-ld:AgriCropDeclaration:acme:d1', campaignYear: 2027, declaredCrop: 'trigo' };
const POLY = { type: 'Polygon', coordinates: [[[0, 0], [1, 0], [1, 1], [0, 0]]] };
const SHAPE = { type: 'Polygon', coordinates: [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]] };
const ENC = { id: 'urn:ngsi-ld:SigpacEnclosure:acme:e1', sigpacReference: '31:1:0:0:1:2:3', superficie_admisible_ha: 2.35 };
const AT = { reference: '31:1:0:0:1:2:9', sigpacUse: 'TA', areaHa: 1.82, geometry: POLY, inParcel: null };

/** What the module answers: one enclosure, its entity; a batch, the rows it saved, by id (as the backend of today). */
const savedOne = (b: any) => Promise.resolve({ id: `urn:ngsi-ld:SigpacEnclosure:acme:${b.id}` });
const savedRows = (rows: any[], failed: number[] = []) => ({
  results: rows.map((r, i) => ({ id: r.id, status: 'created', i })).filter((r) => !failed.includes(r.i)).map(({ i, ...r }) => r),
  error_details: failed.length ? failed.map((i) => ({ index: i, id: rows[i].id, error: 'x' })) : null,
});

const h = vi.hoisted(() => {
  class LookupError extends Error {
    constructor(public status: number, public code?: string) { super('lookup'); }
  }
  return {
    LookupError,
    viewer: {
      selectedEntityId: null as string | null, selectedEntityType: null as string | null, cesiumViewer: null as any, isRightPanelOpen: true as boolean,
      setRightPanelOpen: (_open: boolean) => {},
    },
    flowApi: {
      parcel: vi.fn(), linkFarm: vi.fn(), farms: vi.fn(), farmParcels: vi.fn(), declarations: vi.fn(), modules: vi.fn(),
      createDeclaration: vi.fn(), enclosures: vi.fn(), createEnclosure: vi.fn(), createEnclosures: vi.fn(),
      removeEnclosure: vi.fn(), enclosureAt: vi.fn(),
    },
    directApi: { options: vi.fn() },
    scope: { account: 'tenant-a|user-1', managed: '' },
    scopeListeners: new Set<() => void>(),
  };
});
vi.mock('@nekazari/sdk', () => {
  const translation = { t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k) };
  return { useTranslation: () => translation, useViewerOptional: () => h.viewer };
});
vi.mock('../services/cueApi', () => ({
  flowApi: h.flowApi, directApi: h.directApi, LookupError: h.LookupError,
  accountScope: () => h.scope.account,
  currentScope: () => `${h.scope.account}|${h.scope.managed}`,
  managingOther: () => h.scope.managed !== '',
  onScopeChange: (l: () => void) => { h.scopeListeners.add(l); return () => h.scopeListeners.delete(l); }, declaracionesApi: { duplicar: vi.fn() }, recintosApi: { create: vi.fn(), update: vi.fn() },
}));

const { DeclarationFlow } = await import('./DeclarationFlow');
const { CUEEnclosureLayer } = await import('./CUEEnclosureLayer');
const { tapSession, panelMemory } = await import('../lib/tapSession');

let root: Root;
let host: HTMLDivElement;
let panelOpen: ReturnType<typeof vi.fn>;
const never = () => new Promise(() => {});
const settle = () => act(async () => { for (let i = 0; i < 5; i += 1) await new Promise((r) => setTimeout(r, 5)); });
const text = () => host.textContent || '';
const el = <T extends HTMLElement>(id: string) => host.querySelector<T>(`[id="${id}"]`)!;
async function press(label: string, nth = 0) {
  const target = [...host.querySelectorAll<HTMLButtonElement>('button')].filter((b) => b.textContent!.includes(label))[nth];
  if (!target) throw new Error(`no button ${label}`);
  await act(async () => { target.click(); });
  await settle();
}
const hasButton = (label: string) => [...host.querySelectorAll('button')].some((b) => b.textContent!.includes(label));
async function type(id: string, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(el(id), value);
    el(id).dispatchEvent(new Event('input', { bubbles: true }));
  });
}
async function pick(select: HTMLSelectElement, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!.call(select, value);
    select.dispatchEvent(new Event('change', { bubbles: true }));
  });
  await settle();
}
const choose = (id: string, value: string) => pick(el<HTMLSelectElement>(id), value);
/** A tap as the map gives it: the press first, then (the host may select what is under it) the click. */
async function tap(lon: number, lat: number, hostSelects?: string) {
  await act(async () => { (window as any).__press?.({ position: { lon, lat } }); });
  if (hostSelects) { h.viewer.selectedEntityId = hostSelects; await rerender(); }
  await act(async () => { (window as any).__tap({ position: { lon, lat } }); });
  await settle();
}
let panelShown = true;
async function rerender() { await mount(panelShown); }
/** As in the host: the map layer always there, the panel only while it is open. */
async function mount(panel = true) {
  panelShown = panel;
  await act(async () => {
    root.render(React.createElement(React.Fragment, null,
      React.createElement(CUEEnclosureLayer), panel ? React.createElement(DeclarationFlow) : null));
  });
  await settle();
}
const selectParcel = () => { h.viewer.selectedEntityId = PARCEL; h.viewer.selectedEntityType = 'AgriParcel'; };
async function remount() { act(() => root.unmount()); root = createRoot(host); await mount(); }

beforeEach(() => {
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  tapSession.stop();
  tapSession.stop();
  panelMemory.reset();
  h.scope.account = 'tenant-a|user-1';
  h.scope.managed = '';
  Object.values(h.flowApi).forEach((f) => f.mockReset());
  h.directApi.options.mockResolvedValue({ cultivos: [{ codigo: '1', nombre: 'TRIGO BLANDO', tipo: 'C', eppo: 'TRZAX' }] });
  h.viewer.isRightPanelOpen = true;
  h.viewer.selectedEntityId = null;
  h.viewer.selectedEntityType = null;
  panelOpen = vi.fn();
  h.viewer.setRightPanelOpen = panelOpen;
  h.viewer.cesiumViewer = { scene: { canvas: {}, pickPosition: (p: any) => p, globe: { ellipsoid: {} } }, camera: { pickEllipsoid: (p: any) => p } };
  (window as any).Cesium = {
    ScreenSpaceEventHandler: class {
      done = false;
      setInputAction(f: any, type: number) { (window as any)[type === 0 ? '__tap' : '__press'] = f; }
      isDestroyed() { return this.done; }
      destroy() { this.done = true; (window as any).__tap = null; (window as any).__press = null; }
    },
    ScreenSpaceEventType: { LEFT_CLICK: 0, LEFT_DOWN: 1 },
    Cartographic: { fromCartesian: (c: any) => ({ longitude: (c.lon * Math.PI) / 180, latitude: (c.lat * Math.PI) / 180 }) },
    Math: { toDegrees: (r: number) => (r * 180) / Math.PI },
  };
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1280 });
  h.flowApi.farms.mockResolvedValue([{ id: FARM, nombre: 'Finca Demo' }]);
  h.flowApi.modules.mockResolvedValue([{ id: 'catastro-spain' }, { id: 'cue' }]);
  h.flowApi.parcel.mockResolvedValue({ id: PARCEL, name: 'Soto Alto', hasAgriFarm: FARM, location: SHAPE });
  h.flowApi.declarations.mockResolvedValue([DECL]);
  h.flowApi.enclosures.mockResolvedValue([ENC]);
  vi.spyOn(console, 'warn').mockImplementation(() => {});
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.restoreAllMocks();
});

describe('step 1: the parcel', () => {
  it('asks for a parcel on the map, and offers to choose one by farm', async () => {
    await mount();
    expect(text()).toContain('flow.parcel.selectOnMap');
    expect(el('flow-farm-pick')).toBeTruthy();
    expect(h.flowApi.parcel).not.toHaveBeenCalled();
  });

  it('says where to create a farm when there is none', async () => {
    h.flowApi.farms.mockResolvedValue([]);
    await mount();
    expect(text()).toContain('flow.parcel.noFarms');
  });

  it('reads the selected parcel by its whole URN and shows its name', async () => {
    selectParcel();
    await mount();
    expect(h.flowApi.parcel).toHaveBeenCalledWith(PARCEL);
    expect(text()).toContain('Soto Alto');
    expect(text()).toContain('flow.parcel.fromMap');
  });

  it('shows the loading and the failure of the parcel in their own words, and tries again', async () => {
    selectParcel();
    h.flowApi.parcel.mockReturnValue(never());
    await mount();
    expect(text()).toContain('flow.parcel.loading');
    h.flowApi.parcel.mockRejectedValueOnce({ error: 'Internal Server Error' });
    await remount();
    expect(text()).toContain('flow.parcel.loadError');
    expect(text()).not.toContain('Internal Server Error');
    h.flowApi.parcel.mockResolvedValue({ id: PARCEL, name: 'Soto Alto' });
    await press('flow.retry');
    expect(text()).toContain('Soto Alto');
  });
});

describe('step 2: the farm of the parcel', () => {
  it('links an unlinked parcel to the chosen farm by its whole URN, without reading everything again', async () => {
    selectParcel();
    h.flowApi.parcel.mockResolvedValue({ id: PARCEL, name: 'Soto Alto' });
    h.flowApi.linkFarm.mockResolvedValue({});
    await mount();
    expect(text()).toContain('flow.farm.notLinked');
    const reads = h.flowApi.declarations.mock.calls.length;
    await choose('flow-farm-link', FARM);
    await press('flow.farm.link');
    expect(h.flowApi.linkFarm).toHaveBeenCalledWith(PARCEL, FARM);
    expect(text()).toContain('flow.farm.current:{"name":"Finca Demo"}');
    expect(h.flowApi.declarations.mock.calls.length).toBe(reads);
  });

  it('shows a linked farm in one line, with the selector behind «change»', async () => {
    selectParcel();
    await mount();
    expect(text()).toContain('flow.farm.current:{"name":"Finca Demo"}');
    expect(host.querySelector('#flow-farm-link')).toBeNull();
    await press('flow.farm.change');
    expect(el('flow-farm-link')).toBeTruthy();
    await press('common.cancel');
    expect(host.querySelector('#flow-farm-link')).toBeNull();
  });
});

describe('step 3: the declaration', () => {
  it('offers a new declaration when the parcel has none, and sends nothing without a crop', async () => {
    selectParcel();
    h.flowApi.declarations.mockResolvedValue([]);
    await mount();
    expect(text()).toContain('flow.declaration.none');
    await press('flow.declaration.create');
    expect(text()).toContain('flow.declaration.cropRequired');
    expect(h.flowApi.createDeclaration).not.toHaveBeenCalled();
  });

  it('does not let a declaration be created for a parcel without a farm: it would be in no notebook', async () => {
    selectParcel();
    h.flowApi.parcel.mockResolvedValue({ id: PARCEL, name: 'Soto Alto' });
    h.flowApi.declarations.mockResolvedValue([]);
    await mount();
    expect(text()).toContain('flow.declaration.needsFarm');
    expect(hasButton('flow.declaration.create')).toBe(false);
  });

  it('says so, without blocking, when the farms could not be read', async () => {
    selectParcel();
    h.flowApi.parcel.mockResolvedValue({ id: PARCEL, name: 'Soto Alto' });
    h.flowApi.farms.mockRejectedValue(new Error('x'));
    h.flowApi.declarations.mockResolvedValue([]);
    await mount();
    expect(text()).toContain('flow.declaration.farmUnknown');
    expect(hasButton('flow.declaration.create')).toBe(true);
  });

  it('creates it for the parcel of step 1 and goes on to its recintos', async () => {
    selectParcel();
    h.flowApi.declarations.mockResolvedValueOnce([]).mockResolvedValue([{ ...DECL, id: 'urn:ngsi-ld:AgriCropDeclaration:acme:d9' }]);
    h.flowApi.createDeclaration.mockResolvedValue({ id: 'urn:ngsi-ld:AgriCropDeclaration:acme:d9' });
    await mount();
    await type('flow-decl-campaign', '2027');
    await type('flow-decl-crop', 'trigo');
    await pick(host.querySelector<HTMLSelectElement>('select[size]')!, '1|TRZAX');
    await type('flow-decl-area', '4,2');
    await press('flow.declaration.create');
    expect(h.flowApi.createDeclaration).toHaveBeenCalledWith({ parcela_id: PARCEL, campanya: 2027, cultivo: 'TRIGO BLANDO', superficie_ha: 4.2 });
    expect(h.flowApi.enclosures).toHaveBeenCalledWith('d9');
  });

  it('takes the only declaration by itself and reads its recintos by the short id', async () => {
    selectParcel();
    await mount();
    expect(h.flowApi.enclosures).toHaveBeenCalledWith('d1');
    expect(text()).toContain(ENC.sigpacReference);
    expect(text()).toContain('declaration.eligibleHectares:{"ha":"2,35"}');
  });

  it('keeps the crop typed by hand when it is not in the catalogue', async () => {
    selectParcel();
    h.flowApi.declarations.mockResolvedValue([]);
    h.flowApi.createDeclaration.mockResolvedValue({ id: 'urn:ngsi-ld:AgriCropDeclaration:acme:d9' });
    await mount();
    await type('flow-decl-campaign', '2027');
    const free = host.querySelector<HTMLInputElement>('input[aria-label="registro.direct.field.cultivo_nombre"]')!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(free, 'Trigo espelta local');
      free.dispatchEvent(new Event('input', { bubbles: true }));
    });
    await press('flow.declaration.create');
    expect(h.flowApi.createDeclaration.mock.calls[0][0].cultivo).toBe('Trigo espelta local');
  });

  it('warns, without blocking, when the declared crop is not the parcel\'s: the notebook carries the parcel\'s', async () => {
    selectParcel();
    h.flowApi.parcel.mockResolvedValue({ id: PARCEL, name: 'Soto Alto', hasAgriFarm: FARM, cropType: 'cebada' });
    await mount();
    expect(text()).toContain('flow.declaration.cropDiffers:{"crop":"cebada"}');
    h.flowApi.parcel.mockResolvedValue({ id: PARCEL, name: 'Soto Alto', hasAgriFarm: FARM, cropType: 'Trigo' });
    await remount();
    expect(text()).not.toContain('flow.declaration.cropDiffers');
  });

  it('shows the failure of the declarations in its own words', async () => {
    selectParcel();
    h.flowApi.declarations.mockRejectedValue(new Error('boom'));
    await mount();
    expect(text()).toContain('flow.declaration.loadError');
  });
});

describe('step 4: the recintos', () => {
  it('has its loading, failure and empty states, with the add buttons always there', async () => {
    selectParcel();
    h.flowApi.enclosures.mockReturnValue(never());
    await mount();
    expect(text()).toContain('flow.enclosures.loading');
    expect(text()).toContain('flow.tap.start');
    h.flowApi.enclosures.mockRejectedValue(new Error('x'));
    await remount();
    expect(text()).toContain('declaration.enclosuresLoadError');
    h.flowApi.enclosures.mockResolvedValue([]);
    await remount();
    expect(text()).toContain('declaration.noEnclosures');
    expect(text()).toContain('flow.tap.start');
    expect(text()).toContain('flow.advanced');
  });

  it('adds the tapped recinto with no area unless the person declares one', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValue(AT);
    h.flowApi.createEnclosure.mockImplementation(savedOne);
    await mount();
    expect((window as any).__tap).toBeFalsy(); // the map is not listened to until asked
    await press('flow.tap.start');
    expect(text()).not.toContain('declaration.noEnclosures'); // the empty list says nothing while tapping
    await tap(5, 5);
    const [lon, lat] = h.flowApi.enclosureAt.mock.calls[0];
    expect(lon).toBeCloseTo(5, 9);
    expect(lat).toBeCloseTo(5, 9);
    expect(text()).toContain(AT.reference);
    expect(text()).toContain('flow.tap.use:{"use":"TA"}');
    expect(el<HTMLInputElement>(`flow-tap-area-${AT.reference}`).value).toBe('');
    await press('flow.tap.confirmOne');
    expect(h.flowApi.createEnclosure).toHaveBeenCalledWith({ declaracion_id: 'd1', referencia_sigpac: AT.reference, geometria: POLY, id: expect.stringMatching(/^[A-Za-z0-9-]+$/) });
    expect((window as any).__tap).toBeFalsy(); // and it stops listening when done
  });

  it('takes the SIGPAC area only when the person asks for it', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValue(AT);
    h.flowApi.createEnclosure.mockImplementation(savedOne);
    await mount();
    await press('flow.tap.start');
    await tap(5, 5);
    await press('flow.tap.useSigpacArea:{"ha":"1,82"}');
    expect(el<HTMLInputElement>(`flow-tap-area-${AT.reference}`).value).toBe('1,82');
    await press('flow.tap.confirmOne');
    expect(h.flowApi.createEnclosure.mock.calls[0][0].superficie_admisible_ha).toBe(1.82);
  });

  it('adds several taps in one batch', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValueOnce(AT).mockResolvedValueOnce({ ...AT, reference: '31:1:0:0:1:2:8' });
    h.flowApi.createEnclosures.mockImplementation((rows: any[]) => Promise.resolve(savedRows(rows)));
    await mount();
    await press('flow.tap.start');
    await tap(1, 1);
    await tap(2, 2);
    await press('flow.tap.confirmMany');
    expect(h.flowApi.createEnclosures.mock.calls[0][0].map((r: any) => r.referencia_sigpac)).toEqual([AT.reference, '31:1:0:0:1:2:8']);
  });

  it('on a phone, closes the panel to free the map, and the recinto tapped is there when it opens again', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 360 });
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValue(AT);
    await mount();
    await press('flow.tap.start');
    expect(panelOpen).toHaveBeenLastCalledWith(false);
    await mount(false); // the host removes the panel's content when it closes
    expect(text()).toContain('flow.tap.prompt'); // only the notice over the map is left
    h.viewer.selectedEntityId = 'urn:ngsi-ld:AgriParcel:neighbour'; // the tap selected a neighbouring parcel
    await tap(5, 5);
    expect(panelOpen).toHaveBeenLastCalledWith(true);
    await mount(true);
    expect(text()).toContain('Soto Alto'); // still the parcel being worked on
    expect(text()).toContain(AT.reference);
  });

  it('confirms the save, and never says there are none while the list read is a moment behind', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValue(AT);
    h.flowApi.createEnclosure.mockImplementation(savedOne);
    await mount();
    await press('flow.tap.start');
    await tap(5, 5);
    await press('flow.tap.confirmOne');
    expect(text()).toContain(`flow.tap.savedOne:{"ref":"${AT.reference}"}`);
    expect(text()).toContain('flow.tap.savedPending');
    expect(text()).not.toContain('declaration.noEnclosures');
  });

  it('on a phone, offers to go back to the map for the next recinto, and shows over the map what to do', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 360 });
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    let answer!: (v: unknown) => void;
    h.flowApi.enclosureAt.mockResolvedValueOnce(AT).mockReturnValueOnce(new Promise((r) => { answer = r; }));
    panelOpen.mockImplementation((open: boolean) => { h.viewer.isRightPanelOpen = open; });
    await mount();
    await press('flow.tap.start');
    await mount(false);
    expect(text()).toContain('flow.tap.prompt'); // over the map
    await tap(5, 5);
    await mount(true);
    expect(text()).not.toContain('flow.tap.prompt:'); // no banner with the panel open
    await press('flow.tap.another');
    expect(panelOpen).toHaveBeenLastCalledWith(false);
    await mount(false);
    await tap(6, 6);
    expect(text()).toContain('flow.tap.looking'); // the second tap is being looked up
    await act(async () => { answer({ ...AT, reference: '31:1:0:0:1:2:8' }); });
    await settle();
    await mount(true);
    expect(text()).toContain(AT.reference);
    expect(text()).toContain('31:1:0:0:1:2:8');
  });

  it('ends the tapping when it is left: cancel over the map, another parcel chosen elsewhere, the map gone', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 360 });
    selectParcel();
    panelOpen.mockImplementation((open: boolean) => { h.viewer.isRightPanelOpen = open; });
    await mount();
    await press('flow.tap.start');
    await mount(false);
    await press('common.cancel');
    expect(tapSession.get().active).toBe(false);
    expect((window as any).__tap).toBeFalsy();
    expect(panelOpen).toHaveBeenLastCalledWith(true);

    await mount(true);
    await press('flow.tap.start');
    expect(tapSession.get().active).toBe(true);
    h.viewer.selectedEntityId = 'urn:ngsi-ld:AgriParcel:from-the-tree';
    await mount(false);
    expect(tapSession.get().active).toBe(false);
    expect((window as any).__tap).toBeFalsy();

    h.viewer.selectedEntityId = PARCEL;
    await mount(true);
    await press('flow.tap.start');
    act(() => root.unmount());
    root = createRoot(host);
    expect(tapSession.get().active).toBe(false);
  });

  it('a tap on a neighbouring parcel, which the host selects, keeps the tapping and the parcel; the save is confirmed', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 360 });
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValue({ ...AT, inParcel: 'urn:ngsi-ld:AgriParcel:neighbour' });
    h.flowApi.createEnclosure.mockImplementation(savedOne);
    await mount();
    await press('flow.tap.start');
    await mount(false);
    await tap(50, 50, 'urn:ngsi-ld:AgriParcel:neighbour'); // the host selects before the module's click handler runs
    expect(tapSession.get().active).toBe(true);
    expect(h.flowApi.enclosureAt).toHaveBeenCalledTimes(1);
    await mount(true);
    expect(text()).toContain('Soto Alto');
    await press('flow.tap.confirmOne');
    expect(text()).toContain('Soto Alto'); // not the neighbour the tap selected
    expect(text()).toContain(`flow.tap.savedOne:{"ref":"${AT.reference}"}`);
    await mount(false); await mount(true); // and again after the host mounts the panel anew
    expect(text()).toContain(`flow.tap.savedOne:{"ref":"${AT.reference}"}`);
  });

  it('drops a lookup answer that arrives after the tapping it was for ended', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    let late!: (v: unknown) => void;
    h.flowApi.enclosureAt.mockReturnValueOnce(new Promise((r) => { late = r; }));
    await mount();
    await press('flow.tap.start');
    await tap(5, 5);
    await press('common.cancel');
    await press('flow.tap.start');
    await act(async () => { late(AT); });
    await settle();
    expect(tapSession.get().picked).toEqual([]);
    expect(tapSession.get().busy).toBe(false);
    expect(text()).not.toContain(AT.reference);
  });

  it('ignores a second tap while one is looked up, without ending the tapping', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockReturnValueOnce(new Promise(() => {}));
    await mount();
    await press('flow.tap.start');
    await tap(5, 5);
    await tap(6, 6, 'urn:ngsi-ld:AgriParcel:neighbour');
    expect(h.flowApi.enclosureAt).toHaveBeenCalledTimes(1);
    expect(tapSession.get().active).toBe(true);
  });

  it('refuses an area it cannot read, instead of saving the recinto without it', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValue(AT);
    await mount();
    await press('flow.tap.start');
    await tap(5, 5);
    await type(`flow-tap-area-${AT.reference}`, '2,5 ha');
    expect(text()).toContain('flow.areaInvalid');
    const confirm = [...host.querySelectorAll('button')].find((b) => b.textContent!.includes('flow.tap.confirmOne'))!;
    expect(confirm.disabled).toBe(true);
  });

  it('after a batch that partly failed, sends again only the ones that failed', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValueOnce(AT).mockResolvedValueOnce({ ...AT, reference: '31:1:0:0:1:2:8' });
    h.flowApi.createEnclosures.mockImplementation((rows: any[]) => Promise.resolve(savedRows(rows, [1])));
    h.flowApi.createEnclosure.mockImplementation(savedOne);
    await mount();
    await press('flow.tap.start');
    await tap(1, 1);
    await tap(2, 2);
    await press('flow.tap.confirmMany');
    expect(text()).toContain('flow.tap.someFailed:{"n":1}');
    expect(text()).not.toContain(`flow-tap-area-${AT.reference}`);
    await press('flow.tap.confirmOne');
    expect(h.flowApi.createEnclosure.mock.calls[0][0].referencia_sigpac).toBe('31:1:0:0:1:2:8');
    // The one sent again keeps the id it was given when picked: if it had been saved after all, it is found saved.
    expect(h.flowApi.createEnclosure.mock.calls[0][0].id).toBe(h.flowApi.createEnclosures.mock.calls[0][0][1].id);
    expect(text()).toContain('flow.tap.savedMany:{"n":2}');
  });

  it('an answer that names no row saves none: they stay, to be sent again with the same ids', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValueOnce(AT).mockResolvedValueOnce({ ...AT, reference: '31:1:0:0:1:2:8' });
    h.flowApi.createEnclosures.mockResolvedValueOnce({})  // a 2xx that says nothing about the rows
      .mockImplementationOnce((rows: any[]) => Promise.resolve(savedRows(rows)));
    await mount();
    await press('flow.tap.start');
    await tap(1, 1);
    await tap(2, 2);
    await press('flow.tap.confirmMany');
    expect(text()).toContain('flow.tap.notKnown:{"n":2}');
    expect(text()).not.toContain('flow.tap.savedMany');
    expect(tapSession.get().picked).toHaveLength(2);
    await press('flow.tap.confirmMany');
    const [first, again] = h.flowApi.createEnclosures.mock.calls.map((c: any[]) => c[0].map((r: any) => r.id));
    expect(again).toEqual(first);
    expect(text()).toContain('flow.tap.savedMany:{"n":2}');
  });

  it('one enclosure is saved only when the answer is its entity', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValue(AT);
    h.flowApi.createEnclosure.mockResolvedValueOnce({}).mockImplementation(savedOne);
    await mount();
    await press('flow.tap.start');
    await tap(1, 1);
    await press('flow.tap.confirmOne');
    expect(text()).toContain('flow.tap.notKnown:{"n":1}');
    expect(text()).not.toContain('flow.tap.savedOne');
    await press('flow.tap.confirmOne');
    expect(text()).toContain('flow.tap.savedOne');
  });

  it('reads the rows of a batch by index (the module with the parent check) and by id (the one before)', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValueOnce(AT).mockResolvedValueOnce({ ...AT, reference: '31:1:0:0:1:2:8' });
    h.flowApi.createEnclosures.mockImplementationOnce(() => Promise.resolve({
      results: [{ index: 0, id: 'whatever', status: 'created' }], error_details: [{ index: 1, error: 'x' }] }));
    h.flowApi.createEnclosure.mockImplementation(savedOne);
    await mount();
    await press('flow.tap.start');
    await tap(1, 1);
    await tap(2, 2);
    await press('flow.tap.confirmMany');
    expect(text()).toContain('flow.tap.someFailed:{"n":1}');
    expect(text()).not.toContain('flow.tap.notKnown');
    expect(tapSession.get().picked.map((p) => p.e.reference)).toEqual(['31:1:0:0:1:2:8']);
  });

  it('an enclosure dropped, or tapped again in a new tapping, after a failed save keeps its id', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValue(AT);
    h.flowApi.createEnclosure.mockRejectedValueOnce({ error: 'broker_unavailable' })
      .mockRejectedValueOnce({ error: 'broker_unavailable' }).mockImplementation(savedOne);
    await mount();
    await press('flow.tap.start');
    await tap(1, 1);
    await press('flow.tap.confirmOne');        // the answer is lost: it may have been saved
    await press('flow.tap.drop');
    await tap(1, 1);                           // the same enclosure, tapped again
    await press('flow.tap.confirmOne');
    await press('common.cancel');              // a new tapping
    await press('flow.tap.start');
    await tap(1, 1);
    await press('flow.tap.confirmOne');
    const ids = h.flowApi.createEnclosure.mock.calls.map((c: any[]) => c[0].id);
    expect(ids).toHaveLength(3);
    expect(new Set(ids).size).toBe(1);
  });

  it('when another enclosure holds the id, the next try sends a new one', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValueOnce(AT).mockResolvedValueOnce({ ...AT, reference: '31:1:0:0:1:2:8' })
      .mockResolvedValueOnce({ ...AT, reference: '31:1:0:0:1:2:9' });
    h.flowApi.createEnclosures.mockImplementationOnce((rows: any[]) => Promise.resolve({ results: [{ id: rows[0].id, status: 'created' }], error_details: [{ index: 1, id: rows[1].id, error: 'id_conflict' }] }));
    h.flowApi.createEnclosure.mockRejectedValueOnce({ error: 'id_conflict' }).mockImplementation(savedOne);
    await mount();
    await press('flow.tap.start');
    await tap(1, 1);
    await tap(2, 2);
    await press('flow.tap.confirmMany');
    const first = h.flowApi.createEnclosures.mock.calls[0][0][1].id;
    await press('flow.tap.confirmOne');        // the row that clashed, alone: refused again as a single save
    await press('flow.tap.confirmOne');
    const [second, third] = h.flowApi.createEnclosure.mock.calls.map((c: any[]) => c[0].id);
    expect(second).not.toBe(first);
    expect(third).not.toBe(second);
    expect(text()).toContain('flow.tap.savedMany:{"n":2}');
  });

  it('a save whose answer was lost is sent again with the same ids, so nothing is saved twice', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValueOnce(AT).mockResolvedValueOnce({ ...AT, reference: '31:1:0:0:1:2:8' });
    h.flowApi.createEnclosures.mockRejectedValueOnce({ error: 'broker_unavailable' })
      .mockResolvedValueOnce({ error_details: null, results: [{ index: 0, status: 'already_saved' }, { index: 1, status: 'created' }] });
    await mount();
    await press('flow.tap.start');
    await tap(1, 1);
    await tap(2, 2);
    await press('flow.tap.confirmMany');
    await press('flow.tap.confirmMany');
    const [first, again] = h.flowApi.createEnclosures.mock.calls.map((c: any[]) => c[0].map((r: any) => r.id));
    expect(first).toHaveLength(2);
    expect(new Set(first).size).toBe(2);
    expect(again).toEqual(first);
    expect(text()).toContain('flow.tap.savedMany:{"n":2}');
  });

  it('when the lookup cannot be used, keeps the recintos already tapped and says why', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValueOnce(AT).mockRejectedValueOnce(new h.LookupError(429));
    await mount();
    await press('flow.tap.start');
    await tap(1, 1);
    await tap(2, 2);
    expect(text()).toContain('flow.tap.unavailable');
    expect(text()).toContain(AT.reference);
    expect(hasButton('flow.advanced')).toBe(true);
  });

  it('keeps the parcel chosen by farm and the declaration chosen when the panel is mounted again', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 360 });
    const D2 = { id: 'urn:ngsi-ld:AgriCropDeclaration:acme:d2', campaignYear: 2026, declaredCrop: 'cebada' };
    h.flowApi.farmParcels.mockResolvedValue([{ id: PARCEL, name: 'Soto Alto' }]);
    h.flowApi.declarations.mockResolvedValue([DECL, D2]);
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValue(AT);
    await mount();
    await choose('flow-farm-pick', FARM);
    await choose('flow-parcel-pick', PARCEL);
    await choose('flow-decl-pick', D2.id);
    await mount(false); await mount(true); // the panel closed and opened by hand, nothing tapped yet
    expect(text()).toContain('Soto Alto');
    expect(el<HTMLSelectElement>('flow-decl-pick').value).toBe(D2.id);
    await press('flow.tap.start');
    expect(el<HTMLSelectElement>('flow-decl-pick')?.disabled ?? true).toBe(true);
    await mount(false);
    await tap(5, 5); // a tap outside any platform parcel: nothing selected on the map
    await mount(true);
    expect(text()).toContain('Soto Alto');
    expect(el<HTMLSelectElement>('flow-decl-pick').value).toBe(D2.id);
    expect(text()).toContain(AT.reference);
    await press('common.cancel');
    await mount(false); await mount(true);
    expect(text()).toContain('Soto Alto');
    expect(el<HTMLSelectElement>('flow-decl-pick').value).toBe(D2.id);
  });

  it('closes the edit of a recinto when the declaration changes: it is never moved to another', async () => {
    selectParcel();
    const D2 = { id: 'urn:ngsi-ld:AgriCropDeclaration:acme:d2', campaignYear: 2026, declaredCrop: 'cebada' };
    h.flowApi.declarations.mockResolvedValue([DECL, D2]);
    await mount();
    await choose('flow-decl-pick', DECL.id);
    await press('common.edit');
    expect(text()).toContain('enclosures.titleEdit');
    await choose('flow-decl-pick', D2.id);
    expect(text()).not.toContain('enclosures.titleEdit');
  });

  it('empties the tapping when the organisation changes, also with a lookup or a save on its way', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    let lookup!: (v: unknown) => void;
    h.flowApi.enclosureAt.mockResolvedValueOnce(AT).mockReturnValueOnce(new Promise((r) => { lookup = r; }));
    let saved!: (v: unknown) => void;
    h.flowApi.createEnclosure.mockReturnValue(new Promise((r) => { saved = r; }));
    await mount();
    await press('flow.tap.start');
    await tap(1, 1);
    await tap(2, 2); // a second lookup on its way
    h.scope.account = 'tenant-b|user-1'; // the host switched organisation without reloading
    await mount();
    expect(tapSession.get().active).toBe(false);
    expect(tapSession.get().picked).toEqual([]);
    expect((window as any).__tap).toBeFalsy();
    await act(async () => { lookup({ ...AT, reference: '31:1:0:0:1:2:8' }); });
    await settle();
    expect(text()).not.toContain('31:1:0:0:1:2:8');
    expect(text()).not.toContain(AT.reference);

    // A save on its way when a manager moves to another farm: sent for the first one, never shown on the second.
    h.scope.account = 'tenant-a|user-1';
    h.flowApi.enclosureAt.mockResolvedValue(AT);
    await mount();
    await press('flow.tap.start');
    await tap(1, 1);
    await press('flow.tap.confirmOne');
    h.scope.managed = 'tenant-c';
    act(() => { h.scopeListeners.forEach((l) => l()); });
    await act(async () => { saved({}); });
    await settle();
    expect(tapSession.get().active).toBe(false);
    expect(tapSession.get().last).toBeNull();
    expect(text()).not.toContain('flow.tap.savedOne');
  });

  it('keeps the choices for the organisation and person they were made for', async () => {
    h.flowApi.farmParcels.mockResolvedValue([{ id: PARCEL, name: 'Soto Alto' }]);
    await mount();
    await choose('flow-farm-pick', FARM);
    await choose('flow-parcel-pick', PARCEL);
    expect(text()).toContain('Soto Alto');
    h.scope.account = 'tenant-a|user-2';
    act(() => root.unmount()); root = createRoot(host); await mount();
    expect(text()).not.toContain('Soto Alto');
    expect(text()).toContain('flow.parcel.selectOnMap');
  });

  it('for a manager on another farm, uses only the choice by farm, and says nothing of «other parcels»', async () => {
    h.scope.managed = 'tenant-c';
    selectParcel(); // the manager's own parcel, selected on the map
    h.flowApi.farmParcels.mockResolvedValue([{ id: 'urn:ngsi-ld:AgriParcel:managed', name: 'Gestionada' }]);
    h.flowApi.parcel.mockResolvedValue({ id: 'urn:ngsi-ld:AgriParcel:managed', name: 'Gestionada', hasAgriFarm: FARM, location: SHAPE });
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValue({ ...AT, inParcel: 'urn:ngsi-ld:AgriParcel:of-the-manager' });
    await mount();
    expect(h.flowApi.parcel).not.toHaveBeenCalled();
    expect(text()).toContain('flow.parcel.selectOnMap');
    await choose('flow-farm-pick', FARM);
    await choose('flow-parcel-pick', 'urn:ngsi-ld:AgriParcel:managed');
    expect(h.flowApi.parcel).toHaveBeenCalledWith('urn:ngsi-ld:AgriParcel:managed');
    await press('flow.tap.start');
    await tap(5, 5);
    expect(text()).toContain(AT.reference);
    expect(text()).not.toContain('flow.tap.otherParcel');
  });

  it('over the map, with recintos already tapped, only goes back to them: dropping them is the panel\'s', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 360 });
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValue(AT);
    panelOpen.mockImplementation((open: boolean) => { h.viewer.isRightPanelOpen = open; });
    await mount();
    await press('flow.tap.start');
    await mount(false);
    await tap(5, 5);
    await mount(true);
    await type(`flow-tap-area-${AT.reference}`, '1,5');
    await press('flow.tap.another');
    await mount(false);
    expect(hasButton('common.cancel')).toBe(false);
    await press('flow.tap.backToPanel');
    expect(panelOpen).toHaveBeenLastCalledWith(true);
    expect(tapSession.get().active).toBe(true);
    await mount(true);
    expect(el<HTMLInputElement>(`flow-tap-area-${AT.reference}`).value).toBe('1,5');
  });

  it('warns, without blocking, when the recinto may not belong to the parcel', async () => {
    selectParcel();
    h.flowApi.enclosures.mockResolvedValue([]);
    h.flowApi.enclosureAt.mockResolvedValueOnce(AT).mockResolvedValueOnce({ ...AT, reference: '31:1:0:0:1:2:7', inParcel: 'urn:ngsi-ld:AgriParcel:other' });
    await mount();
    await press('flow.tap.start');
    await tap(50, 50); // outside the parcel's shape
    expect(text()).toContain('flow.tap.outsideParcel:{"name":"Soto Alto"}');
    await tap(5, 5);
    expect(text()).toContain('flow.tap.otherParcel');
    expect(hasButton('flow.tap.confirmMany')).toBe(true);
  });

  it('says why a tap adds nothing, and opens the pasted form when the lookup is not open here', async () => {
    selectParcel();
    h.flowApi.enclosureAt
      .mockRejectedValueOnce(new h.LookupError(404, 'no_enclosure'))
      .mockRejectedValueOnce(new h.LookupError(503))
      .mockResolvedValueOnce({ ...AT, geometry: { type: 'MultiPolygon', coordinates: [] } })
      .mockResolvedValueOnce({ ...AT, reference: ENC.sigpacReference })
      .mockRejectedValueOnce(new h.LookupError(403));
    await mount();
    await press('flow.tap.start');
    await tap(1, 1);
    expect(text()).toContain('flow.tap.noEnclosure');
    await tap(1, 1);
    expect(text()).toContain('flow.tap.serviceDown');
    await tap(1, 1);
    expect(text()).toContain('flow.tap.multipolygon');
    await tap(1, 1);
    expect(text()).toContain('flow.tap.alreadyAdded');
    await tap(1, 1);
    expect(text()).toContain('flow.tap.noAccess'); // said, not swallowed by the form
    await press('flow.advanced');
    expect(text()).toContain('enclosures.titleNew');
    expect(h.flowApi.createEnclosure).not.toHaveBeenCalled();
  });

  it('does not offer the tap without the cadastral module, and offers it when that cannot be read', async () => {
    selectParcel();
    h.flowApi.modules.mockResolvedValue([{ id: 'cue' }]);
    await mount();
    expect(text()).toContain('flow.tap.noCadastral');
    expect(hasButton('flow.tap.start')).toBe(false);
    h.flowApi.modules.mockRejectedValue({ status: 500 });
    await remount();
    expect(hasButton('flow.tap.start')).toBe(true);
  });

  it('removes a recinto only after the confirmation, by its short id', async () => {
    selectParcel();
    h.flowApi.removeEnclosure.mockResolvedValue(undefined);
    await mount();
    await press('flow.remove.button');
    expect(text()).toContain(`flow.remove.question:{"ref":"${ENC.sigpacReference}"}`);
    expect(h.flowApi.removeEnclosure).not.toHaveBeenCalled();
    await press('common.cancel');
    expect(text()).not.toContain('flow.remove.question');
    await press('flow.remove.button');
    await press('flow.remove.confirm');
    expect(h.flowApi.removeEnclosure).toHaveBeenCalledWith('e1');
    expect(h.flowApi.enclosures).toHaveBeenCalledTimes(2);
  });

  it('without a map, offers only the pasted form', async () => {
    selectParcel();
    h.viewer.cesiumViewer = null;
    await mount();
    expect(text()).toContain('flow.tap.noMap');
    expect(hasButton('flow.tap.start')).toBe(false);
  });
});
