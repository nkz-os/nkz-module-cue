import { efficacyKey, noticeKeys } from './registro';
import { describe, expect, it } from 'vitest';
import {
  RegistroRow, canChooseEnclosures, completionErrorKey, confirmedEnclosures, cropOrSituation, entityIdOf,
  exceedsEnclosures, causeKey, isSendable, shownMissing, landSituationError,
  missingKey, needsLandSituation, pendingOf, reasonError, registerErrorKey, ruleKey, rowsOf, validationKey,
  warnBeforeExport,
} from './registro';

const row = (over: Partial<RegistroRow> = {}): RegistroRow => ({
  registro_id: 'urn:ngsi-ld:AgriPhytosanitary:acme:op-1', operacion_id: 'urn:ngsi-ld:AgriParcelOperation:acme:op-1',
  version: 1, estado_registro: 'vigente', validacion_estado: 'valido', validacion_causa: null, validacion_motivos: null,
  copia_legal: 'presente', fecha: '2026-05-01', hora_inicio: '08:30', zona_horaria: 'Europe/Madrid',
  parcela_id: 'urn:ngsi-ld:AgriParcel:acme:p-1', parcela_nombre: 'Parcela A', recintos_sigpac: 'no_disponible',
  cultivo_eppo: 'TRZAX', cultivo_nombre: 'trigo blando', situacion_tierra: null, bbch: '07', producto: 'Producto A',
  numero_registro: 'ES-00001', dosis: 1.5, unidad_dosis: 'L/ha', superficie_tratada_ha: 2.5, plaga: 'Oidio', faltan: [],
  ...over,
});

describe('registro', () => {
  it('lists what the record should also state without holding it back', () => {
    const r = row({ avisos_registro: ['plaga', 'cultivo_sin_eppo'] });
    expect(shownMissing(r)).toEqual(['plaga', 'cultivo_sin_eppo']);
    expect(shownMissing(r).map(missingKey)).toEqual(['registro.missing.plaga', 'registro.missing.cultivo_sin_eppo']);
    expect(isSendable(r)).toBe(true);
    expect(shownMissing(row({ faltan: ['dosis'] }))).toEqual(['dosis']); // an older backend
  });

  it('takes the entity id from the record urn', () => {
    expect(entityIdOf('urn:ngsi-ld:AgriPhytosanitary:acme:op-1')).toBe('op-1');
  });

  it('reads rows only from a register answer', () => {
    expect(rowsOf({ registros: [row()] })).toHaveLength(1);
    expect(rowsOf({ error: 'x' })).toEqual([]);
    expect(rowsOf(null)).toEqual([]);
  });

  it('asks for the land situation only where the backend accepts it', () => {
    const missing = { faltan: ['cultivo_o_situacion'], cultivo_eppo: null, cultivo_nombre: null };
    expect(needsLandSituation(row(missing))).toBe(true);
    expect(needsLandSituation(row({ ...missing, estado_registro: 'anulado' }))).toBe(false);
    expect(needsLandSituation(row({ ...missing, copia_legal: 'desfasada' }))).toBe(false);
    expect(needsLandSituation(row({ ...missing, copia_legal: 'ausente' }))).toBe(false);
    expect(needsLandSituation(row())).toBe(false);
    expect(needsLandSituation(row({ faltan: null }))).toBe(false);
  });

  it('follows the backend send gate', () => {
    expect(isSendable(row())).toBe(true);
    expect(isSendable(row({ validacion_estado: 'no_validado' }))).toBe(false);
    expect(isSendable(row({ faltan: ['dosis'] }))).toBe(false);
    expect(isSendable(row({ copia_legal: 'desfasada' }))).toBe(false);
    expect(isSendable(row({ estado_registro: 'anulado' }))).toBe(false);
  });

  it('checks the land situation text like the backend', () => {
    expect(landSituationError('  ')).toBe('empty');
    expect(landSituationError('x'.repeat(201))).toBe('tooLong');
    expect(landSituationError(` ${'x'.repeat(200)} `)).toBeNull();
    expect(landSituationError('barbecho')).toBeNull();
  });

  it('maps codes to translation keys, unknown ones to a generic key', () => {
    expect(validationKey(row({ validacion_estado: null }))).toBe('registro.validation.none');
    expect(validationKey(row({ validacion_estado: 'no_valido' }))).toBe('registro.validation.no_valido');
    expect(causeKey('catalogo_vacio')).toBe('registro.cause.catalogo_vacio');
    expect(causeKey('new_cause')).toBe('registro.cause.other');
    expect(causeKey(null)).toBeNull();
    expect(ruleKey('dosis_legal')).toBe('registro.rule.dosis_legal');
    expect(ruleKey('zzz')).toBe('registro.rule.other');
    expect(missingKey('cultivo_o_situacion')).toBe('registro.missing.cultivo_o_situacion');
    expect(missingKey('aplicador')).toBe('registro.missing.aplicador');
    expect(missingKey('equipo')).toBe('registro.missing.equipo');
    expect(missingKey('zzz')).toBe('registro.missing.other');
    expect(completionErrorKey({ error: 'land_situation_not_needed' })).toBe('registro.error.land_situation_not_needed');
    expect(completionErrorKey({ error: 'HTTP 500' })).toBe('registro.error.generic');
    expect(completionErrorKey(new Error('x'))).toBe('registro.error.generic');
  });

  it('asks for the treated enclosures only where the parcel has several', () => {
    const two = { recintos_parcela_detalle: [{ referencia: 'a' }, { referencia: 'b' }] };
    expect(canChooseEnclosures(row(two))).toBe(true);
    expect(canChooseEnclosures(row())).toBe(false);
    expect(canChooseEnclosures(row({ recintos_parcela_detalle: [{ referencia: 'a' }] }))).toBe(false);
    expect(canChooseEnclosures(row({ ...two, estado_registro: 'anulado' }))).toBe(false);
    expect(canChooseEnclosures(row({ ...two, copia_legal: 'desfasada' }))).toBe(false);
  });

  it('takes as confirmed only what the user confirmed', () => {
    expect(confirmedEnclosures(row({ recintos_sigpac: ['a'], recintos_confirmado_en: 'T' }))).toEqual(['a']);
    expect(confirmedEnclosures(row({ recintos_sigpac: ['a'] }))).toEqual([]);
    expect(confirmedEnclosures(row({ recintos_sigpac: 'sin_indicar', recintos_confirmado_en: 'T' }))).toEqual([]);
  });

  it('warns when the treated area is larger than the chosen enclosures', () => {
    const r = row({ superficie_tratada_ha: 2.5,
      recintos_parcela_detalle: [{ referencia: 'a', solape_ha: 1 }, { referencia: 'b', solape_ha: 2 }, { referencia: 'c' }] });
    expect(exceedsEnclosures(r, ['a'])).toBe(true);
    expect(exceedsEnclosures(r, ['a', 'b'])).toBe(false);
    expect(exceedsEnclosures(r, ['a', 'c'])).toBe(false);
    expect(exceedsEnclosures(r, [])).toBe(false);
    expect(exceedsEnclosures({ ...r, superficie_tratada_ha: null }, ['a'])).toBe(false);
  });

  it('never takes an unchecked register for a complete one', () => {
    const item = { operacion_id: 'x' };
    expect(warnBeforeExport(pendingOf({ sin_registrar: [], sin_completar: [] }))).toBe(false);
    expect(warnBeforeExport(pendingOf({ sin_registrar: [item], sin_completar: [] }))).toBe(true);
    expect(warnBeforeExport(pendingOf({ sin_registrar: [], sin_completar: [item] }))).toBe(true);
    for (const unchecked of [{ sin_registrar: null, sin_completar: null }, { registros: [] }, null]) {
      expect(pendingOf(unchecked)).toEqual({ kind: 'unknown' });
      expect(warnBeforeExport(pendingOf(unchecked))).toBe(true);
    }
  });

  it('explains a failed registration and checks the reason like the backend', () => {
    expect(registerErrorKey({ status: 403, body: null })).toBe('registro.pending.error.forbidden');
    expect(registerErrorKey({ status: 410, body: { detail: { error: 'record_withdrawn' } } })).toBe('registro.pending.error.record_withdrawn');
    expect(registerErrorKey(new TypeError('network'))).toBe('registro.pending.error.generic');
    expect(reasonError('  ')).toBe('empty');
    expect(reasonError('x'.repeat(301))).toBe('tooLong');
    expect(reasonError('duplicado')).toBeNull();
  });

  it('shows the crop of the day before the land situation', () => {
    expect(cropOrSituation(row())).toEqual({ kind: 'crop', text: 'trigo blando (TRZAX)' });
    expect(cropOrSituation(row({ cultivo_eppo: null, cultivo_nombre: null, situacion_tierra: 'barbecho' })))
      .toEqual({ kind: 'situation', text: 'barbecho' });
    expect(cropOrSituation(row({ cultivo_eppo: null, cultivo_nombre: null }))).toEqual({ kind: 'none', text: '' });
  });
});

describe('what the register asks for and a record does not state', () => {
  const row: any = { estado_registro: 'vigente', copia_legal: 'presente', cultivo_eppo: 'TRZAX', dosis: 1, superficie_tratada_ha: 2, asesor_nombre: null };
  it('an older backend does not know: nothing is said', () => {
    const { asesor_nombre: _, ...older } = row;
    expect(noticeKeys(older)).toEqual([]);
  });
  it('is said, one by one', () => {
    expect(noticeKeys(row)).toEqual(['registro.gaps.noVariety', 'registro.gaps.noEfficacy', 'registro.gaps.noTotal']);
    expect(noticeKeys({ ...row, cultivo_variedad: 'V', eficacia: 'good', cantidad_total: 2 })).toEqual([]);
  });
  it('a treatment without a crop needs no variety, and a withdrawn record nothing', () => {
    expect(noticeKeys({ ...row, cultivo_eppo: null, eficacia: 'x', cantidad_total: 2 })).toEqual([]);
    expect(noticeKeys({ ...row, estado_registro: 'anulado' })).toEqual([]);
  });
  it('a stored efficacy is translated, a free text of before is not', () => {
    expect(efficacyKey('fair')).toBe('registro.efficacy.fair');
    expect(efficacyKey('Muy buena')).toBeNull();
  });
});
