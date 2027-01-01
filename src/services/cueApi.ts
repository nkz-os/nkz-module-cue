import { NKZClient } from '@nekazari/sdk';

const getTenantId = (): string | null => {
  if (typeof window === 'undefined') return null;
  return (window as any).__nekazariAuthContext?.tenantId ?? null;
};

const getApiUrl = (): string => {
  if (typeof window !== 'undefined') {
    const env = (window as any).__ENV__;
    if (env?.VITE_API_URL) return String(env.VITE_API_URL).replace(/\/$/, '');
    if (env?.API_URL) return String(env.API_URL).replace(/\/$/, '');
    const origin = window.location.origin;
    if (origin.includes('nekazari.')) return origin.replace('nekazari.', 'nkz.');
  }
  return '';
};

// Generic GET/POST wrappers

let _gestorTargetTenant: string | null = null;

const scopeListeners = new Set<() => void>();

export function setGestorTargetTenant(tenantId: string | null) {
  const changed = tenantId !== _gestorTargetTenant;
  _gestorTargetTenant = tenantId;
  if (changed) scopeListeners.forEach((l) => l());
}

/** Whether a manager is working on another organisation's farm now. */
export function managingOther(): boolean {
  return _gestorTargetTenant != null;
}

/** The person and organisation the host signed in: what is kept in the panel belongs to them. */
export function accountScope(): string {
  const ctx = typeof window === 'undefined' ? null : (window as any).__nekazariAuthContext;
  return `${ctx?.tenantId ?? ''}|${ctx?.user?.id ?? ''}`;
}

/** The organisation the calls go to now (the managed one, if any), with the person: what is tapped belongs to it. */
export function currentScope(): string {
  return `${accountScope()}|${_gestorTargetTenant ?? ''}`;
}

/** Told when the managed organisation changes. */
export function onScopeChange(listener: () => void): () => void {
  scopeListeners.add(listener);
  return () => { scopeListeners.delete(listener); };
}

export function getGestorTargetTenant(): string | null {
  return _gestorTargetTenant;
}

function appendGestorParam(url: URL): void {
  if (_gestorTargetTenant) url.searchParams.set('gestor_tenant', _gestorTargetTenant);
}

export async function cueGet(path: string, params?: Record<string, string>): Promise<any> {
  const url = new URL(`${getApiUrl()}/api/cue${path}`);
  if (params) Object.entries(params).forEach(([k, v]) => { if (v) url.searchParams.set(k, v); });
  appendGestorParam(url);
  const response = await fetch(url.toString(), { credentials: 'include' });
  if (!response.ok) {
    const err = await response.json().catch(() => ({ error: `HTTP ${response.status}` }));
    throw err;
  }
  return response.json();
}

/**
 * The body of a 2xx from the module. The module answers JSON; a 204 carries nothing. Any other 2xx (empty, or a page
 * from something that is not the module) is not the module's answer, so it is never taken for a save.
 */
async function moduleBody(response: Response): Promise<any> {
  if (response.status === 204) return {};
  try {
    return await response.json();
  } catch {
    throw { error: 'invalid_response', status: response.status };
  }
}

export async function cuePost(path: string, data: any): Promise<any> {
  const url = new URL(`${getApiUrl()}/api/cue${path}`);
  appendGestorParam(url);
  const response = await fetch(url.toString(), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    body: JSON.stringify(data),
  });
  if (!response.ok) throw await response.json().catch(() => ({ error: `HTTP ${response.status}` }));
  return moduleBody(response);
}

export async function cuePut(path: string, data: any): Promise<any> {
  const url = new URL(`${getApiUrl()}/api/cue${path}`);
  appendGestorParam(url);
  const response = await fetch(url.toString(), {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    body: JSON.stringify(data),
  });
  if (!response.ok) {
    const err = await response.json().catch(() => ({ error: `HTTP ${response.status}` }));
    throw err;
  }
  return moduleBody(response);
}

export async function cueDelete(path: string): Promise<void> {
  const url = new URL(`${getApiUrl()}/api/cue${path}`);
  appendGestorParam(url);
  const response = await fetch(url.toString(), {
    method: 'DELETE',
    credentials: 'include',
  });
  if (!response.ok) {
    const err = await response.json().catch(() => ({ error: `HTTP ${response.status}` }));
    throw err;
  }
}

// Entity endpoints
export const explotacionesApi = {
  list: (filters?: Record<string, string>) => cueGet('/explotaciones', filters),
  get: (id: string) => cueGet(`/explotaciones/${id}`),
  create: (data: any) => cuePost('/explotaciones', data),
  update: (id: string, data: any) => cuePut(`/explotaciones/${id}`, data),
  delete: (id: string) => cueDelete(`/explotaciones/${id}`),
  restore: (id: string) => cuePost(`/explotaciones/${id}/restore`, {}),
  listParcelas: (farmId: string) => cueGet(`/explotaciones/${farmId}/parcelas`),
};

export const parcelasApi = {
  get: (id: string) => cueGet(`/parcelas/${id}`),
  create: (data: any) => cuePost('/parcelas', data),
  update: (id: string, data: any) => cuePut(`/parcelas/${id}`, data),
  delete: (id: string) => cueDelete(`/parcelas/${id}`),
  restore: (id: string) => cuePost(`/parcelas/${id}/restore`, {}),
  listDeclaraciones: (parcelId: string) => cueGet(`/parcelas/${parcelId}/declaraciones`),
};

export const declaracionesApi = {
  get: (id: string) => cueGet(`/declaraciones/${id}`),
  create: (data: any) => cuePost('/declaraciones', data),
  update: (id: string, data: any) => cuePut(`/declaraciones/${id}`, data),
  delete: (id: string) => cueDelete(`/declaraciones/${id}`),
  restore: (id: string) => cuePost(`/declaraciones/${id}/restore`, {}),
  duplicar: (id: string, campanya?: number) => cuePost(`/declaraciones/${id}/duplicar`, { campanya }),
};

export const recintosApi = {
  listByDeclaracion: (declId: string) => cueGet(`/declaraciones/${declId}/recintos`),
  get: (id: string) => cueGet(`/recintos/${id}`),
  create: (data: any) => cuePost('/recintos', data),
  createBatch: (recintos: any[]) => cuePost('/recintos/batch', { recintos }),
  update: (id: string, data: any) => cuePut(`/recintos/${id}`, data),
  delete: (id: string) => cueDelete(`/recintos/${id}`),
  restore: (id: string) => cuePost(`/recintos/${id}/restore`, {}),
};

export const tratamientosApi = {
  list: (filters?: Record<string, string>) => cueGet('/tratamientos', filters),
  get: (id: string) => cueGet(`/tratamientos/${id}`),
  create: (data: any) => cuePost('/tratamientos', data),
  update: (id: string, data: any) => cuePut(`/tratamientos/${id}`, data),
  delete: (id: string) => cueDelete(`/tratamientos/${id}`),
  restore: (id: string) => cuePost(`/tratamientos/${id}/restore`, {}),
  validate: (data: any) => cuePost('/validate', data),
};

export const fertilizacionesApi = {
  list: (filters?: Record<string, string>) => cueGet('/fertilizaciones', filters),
  get: (id: string) => cueGet(`/fertilizaciones/${id}`),
  create: (data: any) => cuePost('/fertilizaciones', data),
  update: (id: string, data: any) => cuePut(`/fertilizaciones/${id}`, data),
  delete: (id: string) => cueDelete(`/fertilizaciones/${id}`),
  restore: (id: string) => cuePost(`/fertilizaciones/${id}/restore`, {}),
};

export const catalogosApi = {
  compacto: (version: string | null) => cueGet('/catalogo/compacto', version ? { version } : undefined),
  usados: () => cueGet('/catalogo/usados'),
  productosRopo: (filters?: Record<string, string>) => cueGet('/productos-ropo', filters),
  productoRopo: (numeroRegistro: string) => cueGet(`/productos-ropo/${encodeURIComponent(numeroRegistro)}`),
  productosFertilizantes: (filters?: Record<string, string>) => cueGet('/productos-fertilizantes', filters),
  productoFertilizante: (numeroRegistro: string) => cueGet(`/productos-fertilizantes/${numeroRegistro}`),
  endpointsAutonomicos: () => cueGet('/endpoints-autonomicos'),
};

// Firma (AutoFirma ephemeral cert flow)
export const firmaApi = {
  uploadCert: (farmId: string, certB64: string, password: string) =>
    cuePost(`/firma/${farmId}`, { certificado: certB64, contrasena: password }),
  purgeCert: () => cueDelete('/firma'),
};

// Submission flow
export const submissionsApi = {
  submit: (farmId: string, data?: any) => cuePost(`/submit/${farmId}`, data || {}),
  get: (ticketId: string, provincia: string) => cueGet(`/submission/${ticketId}`, { provincia }),
  list: (filters?: Record<string, string>) => cueGet('/submissions', filters),
};

export const gestorApi = {
  tenants: () => cueGet('/gestor/tenants'),
  submissions: (filters?: Record<string, string>) => cueGet('/gestor/submissions', filters),
  solicitarAcceso: (farmerEmail: string) =>
    cuePost('/gestor/solicitar-acceso', { farmer_email: farmerEmail }),
};

// Authorization management (farmer side)
export const autorizacionesApi = {
  list: () => cueGet('/gestor/mis-autorizaciones'),
  solicitar: (gestorEmail: string) =>
    cuePost('/gestor/solicitar', { gestor_email: gestorEmail }),
  revocar: (id: number) => cueDelete(`/gestor/autorizar/${id}`),
  aprobar: (id: number) => cuePut(`/gestor/autorizar/${id}/aprobar`, {}),
  rechazar: (id: number) => cuePut(`/gestor/autorizar/${id}/rechazar`, {}),
};

// Consolidated campaign notebook (reads field-operations + FaST + core)
export const cuadernoApi = {
  getCampaign: (campaign: number, zvn: boolean = false) =>
    cueGet(`/cuaderno/${campaign}`, { zvn: zvn ? 'true' : 'false' }),
  downloadExport: async (
    campaign: number,
    format: 'pdf' | 'xlsx' | 'html',
    zvn: boolean = false,
  ): Promise<void> => {
    const url = new URL(`${getApiUrl()}/api/cue/cuaderno/${campaign}/export`);
    url.searchParams.set('format', format);
    url.searchParams.set('zvn', zvn ? 'true' : 'false');
    appendGestorParam(url);
    const response = await fetch(url.toString(), { credentials: 'include' });
    if (!response.ok) {
      const err = await response.json().catch(() => ({ error: `HTTP ${response.status}` }));
      throw err;
    }
    const blob = await response.blob();
    const objectUrl = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = objectUrl;
    a.download = `cuaderno-cue-${campaign}.${format}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(objectUrl);
  },
};

// Phytosanitary register (Reg. (UE) 2023/564), read from cue's record ledger
/** Records made in cue without a field operation: treatments of seed and of closed spaces (PND-747/748). */
export const directApi = {
  options: () => cueGet('/registros-directos/opciones'),
  create: (body: Record<string, unknown>) => cuePost('/registros-directos', body),
  complete: (id: string, body: Record<string, unknown>) => cuePost(`/registros-directos/${encodeURIComponent(id)}/completar`, body),
};

export const registroApi = {
  listCampaign: (campaign: number) =>
    cueGet('/registro-fitosanitario/export', { formato: 'json', campana: String(campaign) }),
  downloadCampaign: async (campaign: number, format: 'csv' | 'json'): Promise<void> => {
    const url = new URL(`${getApiUrl()}/api/cue/registro-fitosanitario/export`);
    url.searchParams.set('formato', format);
    url.searchParams.set('campana', String(campaign));
    appendGestorParam(url);
    const response = await fetch(url.toString(), { credentials: 'include' });
    if (!response.ok) {
      const err = await response.json().catch(() => ({ error: `HTTP ${response.status}` }));
      throw err;
    }
    const blob = await response.blob();
    const objectUrl = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = objectUrl;
    a.download = `registro-fitosanitario-${campaign}.${format}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(objectUrl);
  },
  completeLandSituation: (entityId: string, situation: string) =>
    cuePost(`/tratamientos/${encodeURIComponent(entityId)}/campos-legales`, { situacion_tierra: situation.trim() }),
  completeEnclosures: (entityId: string, refs: string[]) =>
    cuePost(`/tratamientos/${encodeURIComponent(entityId)}/campos-legales`, { recintos: refs }),
  completeAdviser: (entityId: string, adviserId: number, day: string) =>
    cuePost(`/tratamientos/${encodeURIComponent(entityId)}/campos-legales`, { asesor_id: adviserId, asesor_validado_el: day }),
  versions: (entityId: string) => cueGet(`/tratamientos/${encodeURIComponent(entityId)}/versiones`),
  withdraw: (entityId: string, reason: string) =>
    cuePost(`/tratamientos/${encodeURIComponent(entityId)}/baja`, { motivo: reason.trim() }),
  restore: (entityId: string, reason: string) =>
    cuePost(`/tratamientos/${encodeURIComponent(entityId)}/restore`, { motivo: reason.trim() }),
  /** Registers a completed treatment: field operations owns the operation and links it to its record. */
  registerOperation: async (operationId: string): Promise<void> => {
    const url = `${getApiUrl()}/api/field-operations/cue/operations/${encodeURIComponent(operationId)}/registrar-siex`;
    const response = await fetch(url, { method: 'POST', credentials: 'include' });
    if (!response.ok) throw { status: response.status, body: await response.json().catch(() => null) };
  },
  lastEnclosures: (parcelUrn: string) => cueGet('/registro-fitosanitario/recintos', { parcela: parcelUrn }),
};

// Legal masters (ROMA equipment + ROPO applicators/advisors)
export const maestrosApi = {
  listEquipos: (incluirInactivos: boolean = false) =>
    cueGet('/equipos-roma', incluirInactivos ? { incluir_inactivos: 'true' } : undefined),
  createEquipo: (data: any) => cuePost('/equipos-roma', data),
  updateEquipo: (id: number, data: any) => cuePut(`/equipos-roma/${id}`, data),
  deleteEquipo: (id: number) => cueDelete(`/equipos-roma/${id}`),
  listAplicadores: (nivel?: string, incluirInactivos: boolean = false) =>
    cueGet('/aplicadores-ropo', { nivel: nivel || '', incluir_inactivos: incluirInactivos ? 'true' : '' }),
  createAplicador: (data: any) => cuePost('/aplicadores-ropo', data),
  updateAplicador: (id: number, data: any) => cuePut(`/aplicadores-ropo/${id}`, data),
  deleteAplicador: (id: number) => cueDelete(`/aplicadores-ropo/${id}`),
};

/** A failed SIGPAC lookup: the HTTP status (0 = no answer) and the error code of the cadastral module. */
export class LookupError extends Error {
  constructor(public status: number, public code?: string) {
    super(`sigpac lookup ${status}${code ? ` ${code}` : ''}`);
  }
}

/**
 * The notebook's first steps. Parcel and farm ids go whole (the platform's URNs); declaration and enclosure
 * routes take the short id. Every id is encoded into the path.
 */
export const flowApi = {
  parcel: (parcelUrn: string) => cueGet(`/parcelas/${encodeURIComponent(parcelUrn)}`),
  linkFarm: (parcelUrn: string, farmUrn: string) =>
    cuePut(`/parcelas/${encodeURIComponent(parcelUrn)}`, { explotacion_id: farmUrn }),
  farms: () => cueGet('/explotaciones'),
  farmParcels: (farmUrn: string) => cueGet(`/explotaciones/${encodeURIComponent(farmUrn)}/parcelas`),
  declarations: (parcelUrn: string) => cueGet(`/parcelas/${encodeURIComponent(parcelUrn)}/declaraciones`),
  createDeclaration: (body: Record<string, unknown>) => cuePost('/declaraciones', body),
  enclosures: (declShortId: string) => cueGet(`/declaraciones/${encodeURIComponent(declShortId)}/recintos`),
  createEnclosure: (body: Record<string, unknown>) => cuePost('/recintos', body),
  createEnclosures: (rows: Record<string, unknown>[]) => cuePost('/recintos/batch', { recintos: rows }),
  removeEnclosure: (encShortId: string) => cueDelete(`/recintos/${encodeURIComponent(encShortId)}`),
  /** The modules this organisation has, as the host reads them. */
  modules: async () => {
    const response = await fetch(`${getApiUrl()}/api/modules/me`, { credentials: 'include' });
    if (!response.ok) throw { status: response.status };
    return response.json();
  },
  /** The recinto under a point, from the cadastral module's SIGPAC lookup, with the person's session. */
  enclosureAt: async (longitude: number, latitude: number) => {
    let response: Response;
    try {
      response = await fetch(`${getApiUrl()}/api/cadastral-api/sigpac/enclosure-at`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ longitude, latitude }),
      });
    } catch (_e) {
      throw new LookupError(0);
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new LookupError(response.status, data?.error);
    return data;
  },
};
