import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';

vi.mock('@nekazari/sdk', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
const lastEnclosures = vi.fn();
const completeEnclosures = vi.fn();
vi.mock('../services/cueApi', () => ({ registroApi: { lastEnclosures, completeEnclosures } }));

const { EnclosuresForm } = await import('./RegistroFitosanitarioPanel');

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
