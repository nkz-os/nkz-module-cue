import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';

vi.mock('@nekazari/sdk', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
  useAuth: () => ({ hasAnyRole: () => false }),
}));
vi.mock('../services/cueApi', () => ({ directApi: {}, registroApi: {}, maestrosApi: {}, catalogosApi: {}, getGestorTargetTenant: () => null }));

const { CompleteDirectForm, DirectRecordCard, DirectRecordsBlock, DirectRecordForm, CropPicker } = await import('./DirectRecords');
const { emptyDirectForm, LOADING_MASTERS } = await import('../lib/registro');

const row = (over: any = {}): any => ({
  registro_id: 'urn:ngsi-ld:AgriPhytosanitary:acme:seedtreat-1', estado_registro: 'vigente', copia_legal: 'presente',
  version: 1, validacion_estado: null, tipo_registro: 'tratamiento_semilla', fecha: '2026-12-20', producto: 'PRODUCTO X',
  numero_registro: 'ES-00599', dosis: 2.5, unidad_dosis: 'L/t', cantidad_tratada: 3, cantidad_tratada_unidad: 't',
  semilla_lote: 'LOTE-1', explotacion_nombre: 'Explotacion Ejemplo', cultivo_nombre: 'trigo', cultivo_eppo: 'TRZAX',
  faltan: ['aplicador'], ...over,
});

const OPTIONS = {
  instalaciones: [{ id: 'urn:b', tipo: 'Building', nombre: 'Almacen 1' }],
  explotaciones: [{ id: 'urn:f', nombre: 'Explotacion Ejemplo' }],
  cultivos: [{ codigo: '9901000000000000', nombre: 'Trigo blando', tipo: 'Vegetal', eppo: 'TRZAX' }],
};

const noDraft: any = { form: null, setForm: () => {}, openMasters: () => {} };
const READY: any = { applicators: { state: 'ready', items: [{ id: 7, nombre: 'Ana', activo: true }] }, equipment: { state: 'ready', items: [{ numero: 'R-1', nombre: 'Barra' }] } };
const show = (over: any = {}) => renderToStaticMarkup(<DirectRecordForm options={OPTIONS} form={emptyDirectForm('semilla', 'k')} setForm={() => {}}
  masters={READY} onOpenMasters={() => {}} onSaved={() => {}} onClose={() => {}} {...over} />);

describe('records made in cue', () => {
  it('prints a seed treatment with its lot, quantity and farm', () => {
    const html = renderToStaticMarkup(<DirectRecordCard row={row()} />);
    for (const text of ['PRODUCTO X', 'LOTE-1', 'Explotacion Ejemplo', '2.5 L/t', 'trigo (TRZAX)', 'registro.direct.field.aplicador',
      'registro.direct.notSent']) {
      expect(html).toContain(text);
    }
  });

  it('prints a closed-space treatment with its facility and volume', () => {
    const html = renderToStaticMarkup(<DirectRecordCard row={row({
      tipo_registro: 'espacio_cerrado', volumen_m3: 800, instalacion_nombre: 'Almacen 1', instalacion_tipo: 'Building',
      cultivo_nombre: null, situacion_tierra: 'almacen vacio', unidad_dosis: 'L/m3', dosis: 0.5 })} />);
    for (const text of ['Almacen 1', 'registro.direct.facility.Building', '800 m³', 'almacen vacio', '0.5 L/m3']) {
      expect(html).toContain(text);
    }
    expect(html).not.toContain('LOTE-1');
  });

  it('lists only direct records, and offers the form only to who may record', () => {
    const rows = [row(), row({ registro_id: 't', tipo_registro: 'tratamiento', producto: 'SPRAYED' })];
    const reader = renderToStaticMarkup(<DirectRecordsBlock draft={noDraft} rows={rows} canManage={false} onChanged={() => {}} renderFooter={() => null} />);
    expect(reader).toContain('PRODUCTO X');
    expect(reader).not.toContain('SPRAYED');
    expect(reader).not.toContain('registro.direct.add');
    const manager = renderToStaticMarkup(<DirectRecordsBlock draft={noDraft} rows={[]} canManage onChanged={() => {}} renderFooter={() => null} />);
    expect(manager).toContain('registro.direct.add'); // negative control: a manager sees it even with no record
    expect(manager).toContain('bg-nkz-accent-base'); // the entry point is a primary button
    expect(manager).toContain('registro.direct.lead');
    expect(renderToStaticMarkup(<DirectRecordsBlock draft={noDraft} rows={[]} canManage={false} onChanged={() => {}} renderFooter={() => null} />)).toBe('');
  });

  it('opens on a seed treatment with the farms and crops to choose', () => {
    const html = show();
    expect(html).toContain('registro.direct.hint.semilla');
    expect(html).toContain('Explotacion Ejemplo');
    expect(html).toContain('registro.direct.cropSearch');
    expect(html).not.toContain('AgriCrop');
    expect(html).toContain('L/1000 seeds');
    expect(html).not.toContain('Almacen 1');
  });
});

describe('crop picker', () => {
  it('shows a chosen MAPA crop by name and EPPO code, never by an id', () => {
    const form = { ...emptyDirectForm('semilla', 'k'), cultivo_mapa: '9901000000000000', cultivo_eppo: 'TRZAX' };
    const html = renderToStaticMarkup(<CropPicker crops={OPTIONS.cultivos} form={form} set={() => {}} inputId="c" />);
    expect(html).toContain('Trigo blando (TRZAX)');
    expect(html).toContain('registro.direct.cropChange');
    expect(html).not.toContain('registro.direct.cropSearch');
  });
});

describe('applicator, pest, equipment and efficacy', () => {
  const campos = ['plaga', 'equipo_roma', 'equipo_descripcion', 'eficacia', 'completar'];

  it('offers them to a backend that takes them, and only the applicator to an older one', () => {
    const now = show({ options: { ...OPTIONS, campos } });
    for (const id of ['direct-aplicador', 'direct-plaga', 'direct-equipo', 'direct-eficacia']) expect(now).toContain(`id="${id}"`);
    expect(now).toContain('registro.direct.equipmentMissing');
    expect(show({ options: { ...OPTIONS, campos }, form: { ...emptyDirectForm('semilla', 'k'), equipo: 'R-1' } })).not.toContain('registro.direct.equipmentMissing');
    const older = show();
    expect(older).toContain('id="direct-aplicador"');
    for (const id of ['direct-plaga', 'direct-equipo', 'direct-eficacia']) expect(older).not.toContain(`id="${id}"`);
  });

  it('explains the situation and the growth stage under their fields, and fills neither', () => {
    const html = show({ form: emptyDirectForm('espacio', 'k') });
    for (const [id, key] of [['direct-situacion', 'situacion_tierra'], ['direct-bbch', 'bbch']]) {
      const input = html.match(new RegExp(`<input[^>]*id="${id}"[^>]*>`))![0];
      expect(input).toContain('value=""');
      expect(input).toContain(`placeholder="registro.direct.example.${key}"`);
      expect(input).toContain(`aria-describedby="${id}-help"`);
      expect(html).toMatch(new RegExp(`<span id="${id}-help"[^>]*>registro.direct.help.${key}</span>`));
    }
  });

  it('tells an empty master, which leads to the masters, from one that could not be read', () => {
    const empty = show({ masters: { ...READY, applicators: { state: 'ready', items: [] } } });
    expect(empty).toContain('registro.direct.noApplicators');
    expect(empty).toContain('registro.direct.openMasters');
    const unreadable = show({ masters: { ...READY, applicators: { state: 'error', items: [] } } });
    expect(unreadable).toContain('registro.direct.applicatorsUnreadable');
    expect(unreadable).not.toContain('registro.direct.openMasters');
    const loading = show({ masters: LOADING_MASTERS });
    expect(loading).not.toContain('registro.direct.noApplicators');
    expect(loading).not.toContain('registro.direct.applicatorsUnreadable');
  });

  it('offers to complete what is missing, then only the efficacy, and nothing on an older backend', () => {
    const button = (over: any) => renderToStaticMarkup(<CompleteDirectForm row={row(over)} onSaved={() => {}} />);
    expect(button({ equipo_descripcion: null })).toContain('registro.direct.complete');
    expect(button({ aplicador_nombre: 'Ana', plaga: 'x', equipo_roma: 'R', equipo_descripcion: null })).toContain('registro.direct.stateEfficacy');
    expect(button({})).toBe('');
  });
});
