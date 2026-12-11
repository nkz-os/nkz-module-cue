import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';

vi.mock('@nekazari/sdk', () => ({
  useTranslation: () => ({ t: (key: string, o?: { n?: number }) => (o?.n === undefined ? key : `${key}:${o.n}`) }),
  useAuth: () => ({ hasAnyRole: () => false }),
}));
const lastEnclosures = vi.fn();
const completeEnclosures = vi.fn();
vi.mock('../services/cueApi', () => ({
  registroApi: { lastEnclosures, completeEnclosures }, getGestorTargetTenant: () => null,
}));

const { EnclosuresForm, MoveRecordForm, PendingBlock, VersionList } = await import('./RegistroFitosanitarioPanel');

const row: any = {
  registro_id: 'urn:ngsi-ld:AgriPhytosanitary:acme:op-1', estado_registro: 'vigente', copia_legal: 'presente',
  parcela_id: 'urn:p', recintos_sigpac: 'sin_indicar', superficie_tratada_ha: 2.5,
  recintos_parcela_detalle: [{ referencia: 'ref-a', solape_ha: 1, uso: 'TA' }, { referencia: 'ref-b' }],
};
const html = (over = {}) => renderToStaticMarkup(<EnclosuresForm row={{ ...row, ...over }} onSaved={() => {}} />);

describe('EnclosuresForm', () => {
  it('lists every enclosure with none ticked, and asks or saves nothing by itself', () => {
    const h = html();
    expect(h.match(/type="checkbox"/g)).toHaveLength(2);
    expect(h).not.toContain('checked');
    expect(h).toContain('ref-a · TA · registro.enclosures.overlap');
    expect(h).toContain('registro.enclosures.copyLast');
    expect(lastEnclosures).not.toHaveBeenCalled();
    expect(completeEnclosures).not.toHaveBeenCalled();
  });

  it('shows the confirmed ones, and the warning when the treated area is larger', () => {
    const confirmed = { recintos_sigpac: ['ref-a'], recintos_confirmado_en: 'T' };
    const h = html(confirmed);
    expect(h).toContain('ref-a');
    expect(h).not.toContain('checkbox');
    expect(h).toContain('registro.enclosures.exceeds');
    expect(html({ ...confirmed, superficie_tratada_ha: 1 })).not.toContain('registro.enclosures.exceeds');
  });
});

describe('PendingBlock', () => {
  const item = (id: string) => ({ operacion_id: id, fecha: '2026-12-11', estado: 'completed', parcela_id: 'urn:p',
    parcela_nombre: 'Parcela A', producto: 'Producto A' });
  const block = (pending: any, canRegister = true) =>
    renderToStaticMarkup(<PendingBlock pending={pending} canRegister={canRegister} onChanged={() => {}} />);

  it('is absent only when the register is known to hold every treatment', () => {
    expect(block({ kind: 'known', unregistered: [], unfinished: [] })).toBe('');
    expect(block({ kind: 'unknown' })).toContain('registro.pending.unknown');
  });

  it('offers to register only to who can', () => {
    const pending = { kind: 'known', unregistered: [item('a'), item('b')], unfinished: [] };
    expect(block(pending)).toContain('registro.pending.unregistered:2');
    expect(block(pending).match(/registro\.pending\.register</g)).toHaveLength(2);
    expect(block(pending, false)).not.toContain('registro.pending.register<');
    expect(block(pending, false)).toContain('registro.pending.askAdviser');
  });

  it('shows apart the ones finished without completing, with no count of zero and no button', () => {
    const h = block({ kind: 'known', unregistered: [], unfinished: [item('a')] });
    expect(h).toContain('registro.pending.unfinished:1');
    expect(h).not.toContain('registro.pending.unregistered');
    expect(h).not.toContain('<button');
  });
});

describe('MoveRecordForm', () => {
  const form = (estado: string) =>
    renderToStaticMarkup(<MoveRecordForm row={{ ...row, estado_registro: estado }} onSaved={() => {}} />);
  it('offers the withdrawal of a current record and the restoration of a withdrawn one', () => {
    expect(form('vigente')).toContain('registro.move.withdraw<');
    expect(form('anulado')).toContain('registro.move.restore<');
  });
});

describe('VersionList', () => {
  const version: any = { version: 1, cambio: 'reemplazo', hasta: '2026-12-11T10:00:00', motivo: 'dosis mal escrita', dia: '2026-12-10',
    producto: 'Producto A', numero_registro: 'ES-1', dosis: 1.5, unidad_dosis: 'L/ha', superficie_tratada_ha: 2 };
  it('says what the version held and why it was replaced', () => {
    const h = renderToStaticMarkup(<VersionList versions={[version]} />);
    expect(h).toContain('registro.versions.change.reemplazo');
    expect(h).toContain('dosis mal escrita');
    expect(h).toContain('Producto A · ES-1 · 2026-12-10 · 1.5 L/ha · 2 ha');
  });
  it('says so when there is none', () => {
    expect(renderToStaticMarkup(<VersionList versions={[]} />)).toContain('registro.versions.none');
  });
});
