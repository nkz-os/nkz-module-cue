import { describe, expect, it } from 'vitest';
import es from '../locales/es.json';
import en from '../locales/en.json';
import { KNOWN_CAUSES, causeKey, completionErrorKey, missingKey, registerErrorKey, ruleKey, versionChangeKey } from './registro';

const lookup = (dict: any, key: string) => key.split('.').reduce((node, part) => node?.[part], dict);

const keys = [
  ...['valido', 'no_valido', 'no_validado', 'none'].map((s) => `registro.validation.${s}`),
  ...[...KNOWN_CAUSES, 'zzz'].map((c) => causeKey(c)!),
  ...['producto_autorizado', 'producto_autorizado_cultivo', 'dosis_legal', 'plazo_seguridad', 'zzz'].map(ruleKey),
  ...['numero_registro', 'dosis', 'superficie_tratada_ha', 'unidad_dosis', 'cultivo_o_situacion', 'recintos_tratados', 'aplicador', 'equipo', 'zzz'].map(missingKey),
  ...['situacion_tierra_invalid', 'land_situation_not_needed', 'record_withdrawn', 'record_in_submission',
    'legal_copy_missing', 'legal_copy_stale', 'record_not_found', 'ledger_unavailable', 'recintos_invalid',
    'enclosures_not_needed', 'motivo_invalid', 'record_manager_required', 'zzz']
    .map((code) => completionErrorKey({ error: code })),
  'registro.legalCopy.ausente', 'registro.legalCopy.desfasada',
  ...['label', 'overlap', 'save', 'copyLast', 'noLast', 'lastError', 'empty', 'confirmed', 'change', 'exceeds']
    .map((k) => `registro.enclosures.${k}`),
  ...['withdraw', 'restore', 'withdrawHint', 'restoreHint', 'reason', 'withdrawConfirm', 'restoreConfirm', 'cancel', 'empty',
    'tooLong', 'withdrawnBecause'].map((k) => `registro.move.${k}`),
  ...['unregistered', 'unfinished', 'unknown', 'askAdviser', 'register', 'noDate', 'exportWarning', 'exportAnyway']
    .map((k) => `registro.pending.${k}`),
  ...['record_withdrawn', 'one_product_per_operation', 'rate_not_a_number', 'operation_date_missing', 'parcel_not_found', 'zzz']
    .map((error) => registerErrorKey({ status: 409, body: { detail: { error } } })),
  registerErrorKey({ status: 403 }),
  ...['show', 'hide', 'none', 'error', 'version'].map((k) => `registro.versions.${k}`),
  ...['reemplazo', 'baja', 'restauracion', 'complecion', 'zzz'].map(versionChangeKey),
  'registro.versions.reason.valoracion', 'registro.versions.reason.asesor', 'registro.total', 'registro.remarks', ...['label', 'good', 'fair', 'poor'].map((k) => `registro.efficacy.${k}`),
  ...['noVariety', 'noEfficacy', 'noTotal'].map((k) => `registro.gaps.${k}`),
  ...['label', 'add', 'change', 'day', 'save', 'none', 'loadError', 'incomplete'].map((k) => `registro.adviser.${k}`),
  ...['asesor_invalid', 'asesor_fecha_invalid'].map((code) => completionErrorKey({ error: code })),
  ...['example', 'help'].flatMap((k) => ['situacion_tierra', 'bbch'].map((f) => `registro.direct.${k}.${f}`)),
  'registro.landSituation.empty', 'registro.landSituation.tooLong', 'nav.registro', 'registro.harvestNotBefore',
];

describe('register strings', () => {
  it.each(keys)('%s exists in es and en', (key) => {
    expect(typeof lookup(es, key)).toBe('string');
    expect(typeof lookup(en, key)).toBe('string');
  });
});
