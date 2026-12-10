import { describe, expect, it } from 'vitest';
import es from '../locales/es.json';
import en from '../locales/en.json';
import { KNOWN_CAUSES, causeKey, completionErrorKey, missingKey, ruleKey } from './registro';

const lookup = (dict: any, key: string) => key.split('.').reduce((node, part) => node?.[part], dict);

const keys = [
  ...['valido', 'no_valido', 'no_validado', 'none'].map((s) => `registro.validation.${s}`),
  ...[...KNOWN_CAUSES, 'zzz'].map((c) => causeKey(c)!),
  ...['producto_autorizado', 'producto_autorizado_cultivo', 'dosis_legal', 'plazo_seguridad', 'zzz'].map(ruleKey),
  ...['numero_registro', 'dosis', 'superficie_tratada_ha', 'cultivo_o_situacion', 'aplicador', 'equipo', 'zzz'].map(missingKey),
  ...['situacion_tierra_invalid', 'land_situation_not_needed', 'record_withdrawn', 'record_in_submission',
    'legal_copy_missing', 'legal_copy_stale', 'record_not_found', 'ledger_unavailable', 'zzz']
    .map((code) => completionErrorKey({ error: code })),
  'registro.legalCopy.ausente', 'registro.legalCopy.desfasada',
  'registro.landSituation.empty', 'registro.landSituation.tooLong', 'nav.registro', 'registro.harvestNotBefore',
];

describe('register strings', () => {
  it.each(keys)('%s exists in es and en', (key) => {
    expect(typeof lookup(es, key)).toBe('string');
    expect(typeof lookup(en, key)).toBe('string');
  });
});
