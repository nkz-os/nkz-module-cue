// The farm screen (PND-773): the API's flat farm view in and out, and its holder block.

export interface HolderForm {
  tipo_persona: 'fisica' | 'juridica';
  nif: string;
  nombre_o_razon_social: string;
  apellidos: string;
  domicilio: string;
  cp: string;
  municipio: string;
  provincia: string;
  telefono: string;
  email: string;
  representante_nif: string;
  representante_nombre: string;
}

export interface FarmForm {
  nombre: string;
  descripcion: string;
  calle: string;
  cp: string;
  municipio: string;
  provincia: string;
  regepa: string;
  cif_entidad_habilitada: string;
  lng: string;
  lat: string;
  titular: HolderForm;
}

export const HOLDER_TEXT_FIELDS = [
  'nombre_o_razon_social', 'apellidos', 'domicilio', 'cp', 'municipio', 'provincia', 'telefono', 'email',
  'representante_nif', 'representante_nombre',
] as const;

const FARM_TEXT_FIELDS = ['nombre', 'descripcion', 'calle', 'cp', 'municipio', 'provincia', 'regepa',
  'cif_entidad_habilitada'] as const;

export const FARM_ERRORS = new Set([
  'nif_invalido', 'representante_nif_invalido', 'nombre_obligatorio', 'nombre_o_razon_social_obligatorio',
  'coordenadas_invalidas', 'explotacion_existente', 'farm_manager_required', 'holder_store_unavailable',
  'broker_unavailable', 'broker_write_failed',
]);

export function emptyFarmForm(): FarmForm {
  return {
    nombre: '', descripcion: '', calle: '', cp: '', municipio: '', provincia: '', regepa: '',
    cif_entidad_habilitada: '', lng: '', lat: '',
    titular: {
      tipo_persona: 'fisica', nif: '', nombre_o_razon_social: '', apellidos: '', domicilio: '', cp: '',
      municipio: '', provincia: '', telefono: '', email: '', representante_nif: '', representante_nombre: '',
    },
  };
}

const text = (v: unknown): string => (v === null || v === undefined ? '' : String(v));

export function farmFormFromView(view: any): FarmForm {
  const form = emptyFarmForm();
  for (const key of FARM_TEXT_FIELDS) form[key] = text(view?.[key]);
  const coords = Array.isArray(view?.coordenadas) ? view.coordenadas : null;
  form.lng = coords ? text(coords[0]) : '';
  form.lat = coords ? text(coords[1]) : '';
  const holder = view?.titular;
  if (holder) {
    form.titular.tipo_persona = holder.tipo_persona === 'juridica' ? 'juridica' : 'fisica';
    form.titular.nif = text(holder.nif);
    for (const key of HOLDER_TEXT_FIELDS) form.titular[key] = text(holder[key]);
  }
  return form;
}

export function hasHolder(form: FarmForm): boolean {
  return Boolean(form.titular.nif.trim() || form.titular.nombre_o_razon_social.trim());
}

export function farmPayload(form: FarmForm): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  for (const key of FARM_TEXT_FIELDS) body[key] = form[key].trim();
  const lng = parseFloat(form.lng);
  const lat = parseFloat(form.lat);
  if (form.lng.trim() && form.lat.trim() && Number.isFinite(lng) && Number.isFinite(lat)) body.coordenadas = [lng, lat];
  if (hasHolder(form)) {
    const holder: Record<string, unknown> = { tipo_persona: form.titular.tipo_persona, nif: form.titular.nif.trim() };
    for (const key of HOLDER_TEXT_FIELDS) holder[key] = form.titular[key].trim();
    body.titular = holder;
  }
  return body;
}

export function farmErrorKey(err: any): string {
  const code = err?.error;
  return typeof code === 'string' && FARM_ERRORS.has(code) ? `farm.errors.${code}` : 'farm.errors.generic';
}
