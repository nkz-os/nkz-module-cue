import { describe, expect, it } from 'vitest';
import { emptyFarmForm, farmErrorKey, farmFormFromView, farmPayload, hasHolder } from './farm';

const view = {
  id: 'urn:ngsi-ld:AgriFarm:acme:f1', nombre: 'Finca Uno', descripcion: '', calle: 'Camino 2', cp: '31001',
  municipio: 'Villa', provincia: 'Navarra', coordenadas: [-1.6, 42.8], regepa: 'ES310000000001',
  cif_entidad_habilitada: '', isActive: true,
  titular: { tipo_persona: 'fisica', nif: '12345678Z', nombre_o_razon_social: 'Ana', apellidos: 'Prueba',
    domicilio: null, cp: null, municipio: null, provincia: null, telefono: null, email: null,
    representante_nif: null, representante_nombre: null },
};

describe('farm form', () => {
  it('reads back what the API returns and sends the same keys', () => {
    const form = farmFormFromView(view);
    expect(form.nombre).toBe('Finca Uno');
    expect(form.lng).toBe('-1.6');
    expect(form.titular.nif).toBe('12345678Z');
    const body = farmPayload(form);
    expect(body).toMatchObject({ nombre: 'Finca Uno', calle: 'Camino 2', cp: '31001', regepa: 'ES310000000001',
      coordenadas: [-1.6, 42.8] });
    expect(body.titular).toMatchObject({ nif: '12345678Z', nombre_o_razon_social: 'Ana', apellidos: 'Prueba' });
    // The holder's NIF never travels outside `titular` (the API refuses a flat nif).
    expect('nif' in body).toBe(false);
  });

  it('sends no holder when its block is empty, and no coordinates unless both are numbers', () => {
    const form = emptyFarmForm();
    form.nombre = 'Finca';
    form.lng = '-1.6';
    expect(hasHolder(form)).toBe(false);
    const body = farmPayload(form);
    expect('titular' in body).toBe(false);
    expect('coordenadas' in body).toBe(false);
  });

  it('a view without the holder (a user who may not read it) keeps an empty holder block', () => {
    const { titular, ...noHolder } = view;
    expect(farmFormFromView(noHolder).titular.nif).toBe('');
  });

  it('maps API error codes to translation keys and anything else to a generic one', () => {
    expect(farmErrorKey({ error: 'nif_invalido' })).toBe('farm.errors.nif_invalido');
    expect(farmErrorKey({ error: 'explotacion_existente', id: 'x' })).toBe('farm.errors.explotacion_existente');
    expect(farmErrorKey({ error: 'something else' })).toBe('farm.errors.generic');
    expect(farmErrorKey(undefined)).toBe('farm.errors.generic');
  });
});
