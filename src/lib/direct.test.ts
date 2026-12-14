import { describe, expect, it } from 'vitest';
import {
  cropMatches, DIRECT_SEED, DIRECT_SPACE, emptyDirectForm, directBody, directErrorKey, directFormErrors, isDirect, isSendable,
  isSeedUse, statesTheRest,
} from './registro';

const seedForm = (over: any = {}) => ({
  ...emptyDirectForm('semilla', 'ab9a5d1e-0d6f-4a4e-9a51-7a9a0b4c2f10'),
  dia: '2026-12-20', producto: 'PRODUCTO X', numero_registro: 'ES-00599', dosis: '2,5', unidad_dosis: 'L/t',
  cantidad_tratada: '3', unidad_cantidad: 't', lote: 'LOTE-1', cultivo_nombre: 'trigo', explotacion_id: 'urn:farm', ...over,
});

const spaceForm = (over: any = {}) => ({
  ...emptyDirectForm('espacio', 'ab9a5d1e-0d6f-4a4e-9a51-7a9a0b4c2f11'),
  dia: '2026-12-21', producto: 'PRODUCTO X', dosis: '0.5', unidad_dosis: 'L/m3', medida: 'volumen', dimension: '800',
  instalacion_id: 'urn:building', situacion_tierra: 'almacen vacio', ...over,
});

describe('records made in cue (PND-747/748)', () => {
  it('tells a direct record from a treatment and a use, and never sends one', () => {
    const row: any = { tipo_registro: DIRECT_SEED, estado_registro: 'vigente', copia_legal: 'presente',
      validacion_estado: 'valido', faltan: [], asesor_nombre: null };
    expect(isDirect(row)).toBe(true);
    expect(isDirect({ ...row, tipo_registro: DIRECT_SPACE })).toBe(true);
    expect(isDirect({ ...row, tipo_registro: 'tratamiento' })).toBe(false);
    expect(isSeedUse(row)).toBe(false);
    expect(isSendable(row)).toBe(false);
    expect(isSendable({ ...row, tipo_registro: 'tratamiento' })).toBe(true); // negative control
    expect(statesTheRest(row)).toBe(false);
  });

  it('builds the seed body the backend takes, decimals with a comma too', () => {
    expect(directBody(seedForm())).toEqual({
      clave: 'ab9a5d1e-0d6f-4a4e-9a51-7a9a0b4c2f10', tipo: 'semilla', dia: '2026-12-20', producto: 'PRODUCTO X',
      numero_registro: 'ES-00599', dosis: 2.5, unidad_dosis: 'L/t', cantidad_tratada: 3, unidad_cantidad: 't',
      lote: 'LOTE-1', cultivo_nombre: 'trigo', explotacion_id: 'urn:farm',
    });
  });

  it('sends a chosen crop instead of its name, and the volume or the surface of a space', () => {
    const mapa = directBody(seedForm({ cultivo_mapa: '9902000000000000', cultivo_eppo: 'HORVW' }));
    expect(mapa).toMatchObject({ cultivo_mapa: '9902000000000000', cultivo_eppo: 'HORVW' });
    expect(mapa).not.toHaveProperty('cultivo_nombre');
    expect(directBody(seedForm())).not.toHaveProperty('cultivo_mapa');
    expect(directBody(spaceForm())).toMatchObject({ tipo: 'espacio', volumen_m3: 800, instalacion_id: 'urn:building',
      situacion_tierra: 'almacen vacio' });
    expect(directBody(spaceForm())).not.toHaveProperty('superficie_m2');
    expect(directBody(spaceForm({ medida: 'superficie', unidad_dosis: 'L/m2' }))).toMatchObject({ superficie_m2: 800 });
  });

  it('says what is missing before sending, as the backend would refuse it', () => {
    expect(directFormErrors(seedForm())).toEqual([]);
    expect(directFormErrors(spaceForm())).toEqual([]);
    expect(directFormErrors(seedForm({ dosis: '0', cantidad_tratada: '', producto: ' ' })))
      .toEqual(['producto', 'dosis', 'cantidad_tratada']);
    expect(directFormErrors(seedForm({ explotacion_id: '', cultivo_nombre: '' }))).toEqual(['cultivo', 'explotacion']);
    expect(directFormErrors(spaceForm({ instalacion_id: '', situacion_tierra: '', dimension: 'x' })))
      .toEqual(['dimension', 'cultivo_o_situacion', 'instalacion']);
    // A unit of the other kind, or of the other measure.
    expect(directFormErrors(seedForm({ unidad_dosis: 'L/m3' }))).toEqual(['unidad_dosis']);
    expect(directFormErrors(spaceForm({ unidad_dosis: 'L/m2' }))).toEqual(['unidad_dosis']);
    expect(directFormErrors(seedForm({ dia: '' }))).toEqual(['dia']);
  });

  it('translates the backend refusals it knows, and anything else generically', () => {
    expect(directErrorKey({ error: 'record_key_conflict' })).toBe('registro.direct.error.record_key_conflict');
    expect(directErrorKey({ error: 'instalacion_not_found' })).toBe('registro.direct.error.instalacion_not_found');
    expect(directErrorKey({ error: 'something_new' })).toBe('registro.direct.error.generic');
    expect(directErrorKey(null)).toBe('registro.direct.error.generic');
  });
});

describe('crop search', () => {
  const crops = [
    { codigo: '1', nombre: 'Trigo blando', tipo: 'Vegetal', eppo: 'TRZAX' },
    { codigo: '2', nombre: 'Cebada', tipo: 'Vegetal', eppo: 'HORVX' },
    { codigo: '3', nombre: 'Judía', tipo: 'Vegetal', eppo: 'PHSVX' },
  ];
  it('finds by name without accents or case, and by EPPO code', () => {
    expect(cropMatches(crops, 'trigo').map((c) => c.codigo)).toEqual(['1']);
    expect(cropMatches(crops, 'JUDIA').map((c) => c.codigo)).toEqual(['3']);
    expect(cropMatches(crops, 'horv').map((c) => c.codigo)).toEqual(['2']);
  });
  it('shows nothing before two letters, and at most the limit', () => {
    expect(cropMatches(crops, 't')).toEqual([]);
    expect(cropMatches([...crops, ...crops, ...crops], 'ceb', 2)).toHaveLength(2);
  });
});
