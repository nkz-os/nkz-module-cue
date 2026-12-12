import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';

vi.mock('@nekazari/sdk', () => ({
  useTranslation: () => ({ t: (key: string, o?: { n?: number }) => (o?.n === undefined ? key : `${key}:${o.n}`) }),
  useAuth: () => ({ hasAnyRole: () => false }),
}));
vi.mock('../services/cueApi', () => ({ registroApi: {}, maestrosApi: {}, getGestorTargetTenant: () => null }));

const { PendingBlock, SeedUseCard, SeedUsesBlock } = await import('./RegistroFitosanitarioPanel');
const { isSeedUse, isSendable, seedNoticeKeys, seedUsesBySowing, statesTheRest } = await import('../lib/registro');

const use = (over: any = {}): any => ({
  registro_id: 'urn:ngsi-ld:AgriPhytosanitary:acme:sow-1-seed-es-00599', estado_registro: 'vigente', copia_legal: 'presente',
  version: 1, validacion_estado: null, tipo_registro: 'uso_semilla_tratada', siembra_id: 'urn:sow-1', fecha: '2026-11-20',
  parcela_nombre: 'Parcela A', producto: 'HILEO NT', numero_registro: 'ES-00599', semilla_lote: 'L-1', semilla_kg: 180,
  semilla_numero_en_catalogo: true, cultivo_nombre: 'trigo blando', faltan: [], asesor_nombre: null, ...over,
});

describe('treated seed helpers', () => {
  it('tells a use from a treatment, and never sends a use as one', () => {
    expect(isSeedUse(use())).toBe(true);
    expect(isSeedUse(use({ tipo_registro: 'tratamiento' }))).toBe(false);
    expect(isSeedUse({ tipo: 'uso_semilla_tratada' })).toBe(true);
    expect(isSendable(use({ validacion_estado: 'valido' }))).toBe(false);
    expect(isSendable(use({ validacion_estado: 'valido', tipo_registro: 'tratamiento' }))).toBe(true); // negative control
    expect(statesTheRest(use())).toBe(false); // no adviser on a use
  });

  it('groups the uses by sowing and leaves treatments out', () => {
    const rows = [use(), use({ registro_id: 'b' }), use({ registro_id: 'c', siembra_id: 'urn:sow-2' }),
      use({ registro_id: 't', tipo_registro: 'tratamiento' })];
    expect(seedUsesBySowing(rows).map((g) => [g.sowing, g.uses.length])).toEqual([['urn:sow-1', 2], ['urn:sow-2', 1]]);
  });

  it('flags a number the catalogue does not hold, not a free text', () => {
    expect(seedNoticeKeys(use({ semilla_numero_en_catalogo: false }))).toEqual(['registro.seed.notInCatalogue']);
    expect(seedNoticeKeys(use({ numero_registro: null, semilla_numero_en_catalogo: null }))).toEqual([]);
    expect(seedNoticeKeys(use())).toEqual([]);
  });
});

describe('SeedUseCard and SeedUsesBlock', () => {
  it('shows product, number, lot, kilograms and that it is not sent as a treatment', () => {
    const h = renderToStaticMarkup(<SeedUseCard row={use()} canManage={false} onChanged={() => {}} />);
    for (const text of ['HILEO NT', 'ES-00599', 'L-1', '180 kg', 'trigo blando', 'registro.seed.notSent']) {
      expect(h).toContain(text);
    }
    expect(h).not.toContain('registro.validation');
  });

  it('says what a use lacks', () => {
    const h = renderToStaticMarkup(<SeedUseCard row={use({ faltan: ['lote'] })} canManage={false} onChanged={() => {}} />);
    expect(h).toContain('registro.missing.lote');
  });

  it('puts the uses under their sowing and is absent without any', () => {
    const h = renderToStaticMarkup(<SeedUsesBlock rows={[use()]} canManage={false} onChanged={() => {}} />);
    expect(h).toContain('registro.seed.title');
    expect(h).toContain('registro.seed.sowing · 2026-11-20 · Parcela A');
    expect(renderToStaticMarkup(<SeedUsesBlock rows={[use({ tipo_registro: 'tratamiento' })]} canManage={false} onChanged={() => {}} />)).toBe('');
  });

  it('labels an unregistered use in the pending list', () => {
    const pending = { kind: 'known', unfinished: [], unregistered: [{ operacion_id: 'urn:u', fecha: '2026-11-20', estado: 'completed',
      parcela_id: 'urn:p', parcela_nombre: 'Parcela A', producto: null, tipo: 'uso_semilla_tratada', siembra_id: 'urn:sow-1' }] };
    const h = renderToStaticMarkup(<PendingBlock pending={pending as any} canRegister={false} onChanged={() => {}} />);
    expect(h).toContain('registro.seed.pendingLabel · 2026-11-20 · Parcela A');
    expect(h).not.toContain('registro.noProduct');
  });
});

describe('the notice a use carries without a verdict', () => {
  const card = (over: any) => renderToStaticMarkup(<SeedUseCard row={use(over)} canManage={false} onChanged={() => {}} />);

  it('says the number is missing for a free-text product', () => {
    const h = card({ numero_registro: null, semilla_numero_en_catalogo: null, faltan: ['numero_registro'], producto: 'Semilla Z' });
    expect(h).toContain('registro.missingLabel');
    expect(h).toContain('registro.missing.numero_registro');
  });

  it('says a number is not in the catalogue', () => {
    expect(card({ semilla_numero_en_catalogo: false })).toContain('registro.seed.notInCatalogue');
  });

  it('says nothing more for a complete use whose number is in the catalogue', () => {
    const h = card({});
    expect(h).not.toContain('registro.missingLabel');
    expect(h).not.toContain('registro.seed.notInCatalogue');
  });
});
