// Phytosanitary register (Reg. (UE) 2023/564) as the backend export gives it: one row per
// treatment, read from cue's ledger (legal copy, verdict, missing fields).

export type ValidationState = 'valido' | 'no_valido' | 'no_validado';

/** A SIGPAC enclosure the parcel touches: never said to be treated by itself. */
export interface ParcelEnclosure {
  referencia: string;
  solape_ha?: number | null;
  uso?: string | null;
  consultado?: string | null;
}

export interface RegistroRow {
  registro_id: string;
  operacion_id: string | null;
  version: number;
  estado_registro: 'vigente' | 'anulado';
  validacion_estado: ValidationState | null;
  validacion_causa: string | null;
  validacion_motivos: string[] | null;
  copia_legal: 'presente' | 'desfasada' | 'ausente';
  fecha: string | null;
  hora_inicio: string | null;
  zona_horaria: string | null;
  parcela_id: string | null;
  parcela_nombre: string | null;
  recintos_sigpac: string[] | string | null;
  cultivo_eppo: string | null;
  cultivo_nombre: string | null;
  situacion_tierra: string | null;
  bbch: string | null;
  producto: string | null;
  numero_registro: string | null;
  dosis: number | string | null;
  unidad_dosis: string | null;
  superficie_tratada_ha: number | string | null;
  plaga: string | null;
  faltan: string[] | null;
  /** Absent from older backends. */
  validacion_avisos?: string[] | null;
  /** First harvest day the safety interval allows, while no harvest is recorded. */
  cosecha_no_antes_de?: string | null;
  /** When the user confirmed which enclosures were treated. */
  recintos_confirmado_en?: string | null;
  recintos_avisos?: string[] | null;
  /** Every enclosure of the parcel; absent from older backends. */
  recintos_parcela_detalle?: ParcelEnclosure[] | null;
  /** Why and when a withdrawn record was withdrawn. */
  baja_motivo?: string | null;
  baja_fecha?: string | null;
  /** Absent from older backends. */
  cultivo_variedad?: string | null;
  eficacia?: string | null;
  observaciones?: string | null;
  cantidad_total?: number | null;
  cantidad_total_unidad?: string | null;
  asesor_nombre?: string | null;
  asesor_validado_el?: string | null;
  /** Treated seed (RD 1311/2012 annex III I.B.e); absent from older backends. */
  tipo_registro?: 'tratamiento' | 'uso_semilla_tratada' | 'tratamiento_semilla' | 'espacio_cerrado' | null;
  siembra_id?: string | null;
  semilla_lote?: string | null;
  semilla_kg?: number | null;
  semilla_numero_en_catalogo?: boolean | null;
  /** On a treatment: the treated seed its crop was sown with, "product (number)". */
  semilla_tratada?: string[] | null;
  /** Records made in cue without an operation (PND-747/748); absent from older backends. */
  cantidad_tratada?: number | null;
  cantidad_tratada_unidad?: string | null;
  volumen_m3?: number | null;
  superficie_m2?: number | null;
  instalacion_id?: string | null;
  instalacion_tipo?: string | null;
  instalacion_nombre?: string | null;
  explotacion_nombre?: string | null;
  instalacion_direccion?: string | null;
  explotacion_direccion?: string | null;
  /** Equipment without a ROMA number, on a record made in cue; the key is absent from older backends. */
  equipo_descripcion?: string | null;
  aplicador_nombre?: string | null;
  equipo_roma?: string | null;
  /** What the record should state and does not; unlike `faltan`, it holds nothing back. */
  avisos_registro?: string[] | null;
}

export const SEED_USE = 'uso_semilla_tratada';

/** A use of treated seed: shown under its sowing, never as a treatment. */
export function isSeedUse(row: { tipo_registro?: string | null; tipo?: string | null }): boolean {
  return row.tipo_registro === SEED_USE || row.tipo === SEED_USE;
}

/** Uses of treated seed by sowing, in the order the rows come (by day). */
export function seedUsesBySowing(rows: RegistroRow[]): { sowing: string; uses: RegistroRow[] }[] {
  const groups = new Map<string, RegistroRow[]>();
  for (const row of rows.filter(isSeedUse)) {
    const key = row.siembra_id || row.registro_id;
    groups.set(key, [...(groups.get(key) || []), row]);
  }
  return [...groups.entries()].map(([sowing, uses]) => ({ sowing, uses }));
}

/** What a use states that a register reader should know: a number the MAPA catalogue does not hold. */
export function seedNoticeKeys(row: RegistroRow): string[] {
  if (row.estado_registro === 'anulado' || !row.numero_registro) return [];
  return row.semilla_numero_en_catalogo === false ? ['registro.seed.notInCatalogue'] : [];
}

export const EFFICACY_VALUES = ['good', 'fair', 'poor'];

/** The translation key of a stored efficacy, or null for a free text of before (shown as it is). */
export function efficacyKey(value: string): string | null {
  return EFFICACY_VALUES.includes(value) ? `registro.efficacy.${value}` : null;
}

/** The answer comes from a backend that knows the fields added in 2026-12 (they come null when empty). */
export function statesTheRest(row: RegistroRow): boolean {
  return row.asesor_nombre !== undefined && !isSeedUse(row) && !isDirect(row);
}

/** What the register asks for and this record does not state: said, never blocking. */
export function noticeKeys(row: RegistroRow): string[] {
  if (!statesTheRest(row) || row.estado_registro === 'anulado' || row.copia_legal === 'ausente') return [];
  const out: string[] = [];
  if ((row.cultivo_eppo || row.cultivo_nombre) && !row.cultivo_variedad) out.push('registro.gaps.noVariety');
  if (!row.eficacia) out.push('registro.gaps.noEfficacy');
  if (row.dosis != null && row.superficie_tratada_ha != null && row.cantidad_total == null) out.push('registro.gaps.noTotal');
  return out;
}

/** An earlier version of a record; `motivo` is why it stopped being the current one. */
export interface RecordVersion {
  version: number;
  cambio: string;
  hasta: string;
  motivo: string | null;
  dia: string | null;
  hora_inicio: string | null;
  producto: string | null;
  numero_registro: string | null;
  dosis: number | null;
  unidad_dosis: string | null;
  superficie_tratada_ha: number | null;
  plaga: string | null;
  bbch: string | null;
  cultivo_nombre: string | null;
  situacion_tierra: string | null;
  aplicador_nombre: string | null;
  equipo_roma: string | null;
  equipo_descripcion?: string | null;
  cultivo_variedad?: string | null;
  eficacia?: string | null;
  observaciones?: string | null;
  asesor_nombre?: string | null;
}

const VERSION_CHANGES = ['reemplazo', 'baja', 'restauracion', 'complecion'];

export function versionChangeKey(change: string): string {
  return `registro.versions.change.${VERSION_CHANGES.includes(change) ? change : 'reemplazo'}`;
}

/** What an earlier version held, on one line. */
export function versionText(v: RecordVersion, efficacy: (value: string) => string = (x) => x): string {
  return [v.producto, v.numero_registro, v.dia, v.hora_inicio,
    v.dosis != null ? `${v.dosis} ${v.unidad_dosis || ''}`.trim() : null,
    v.superficie_tratada_ha != null ? `${v.superficie_tratada_ha} ha` : null,
    v.plaga, v.cultivo_nombre || v.situacion_tierra, v.bbch ? `BBCH ${v.bbch}` : null,
    v.cultivo_variedad, v.aplicador_nombre, v.equipo_roma || v.equipo_descripcion, v.asesor_nombre, v.eficacia && efficacy(v.eficacia), v.observaciones].filter(Boolean).join(' · ');
}

/** A treatment the register does not hold. */
export interface PendingTreatment {
  operacion_id: string;
  fecha: string | null;
  estado: string;
  parcela_id: string | null;
  parcela_nombre: string | null;
  producto: string | null;
  /** Absent from older backends. */
  tipo?: 'tratamiento' | 'uso_semilla_tratada' | null;
  siembra_id?: string | null;
}

/** `unknown`: it could not be checked, which is never the same as none. */
export type Pending =
  | { kind: 'unknown' }
  | { kind: 'known'; unregistered: PendingTreatment[]; unfinished: PendingTreatment[] };

/** Who may withdraw, restore and register: the same roles the backends ask for. */
export const RECORD_MANAGER_ROLES = ['TechnicalConsultant', 'TenantAdmin', 'PlatformAdmin'];
export const REASON_MAX = 300;
const FIXED_REASONS = ['valoracion', 'asesor', 'completado'];

/** The translation key of a reason the backend gives itself, or null for one a person wrote. */
export function fixedReasonKey(reason: string): string | null {
  return FIXED_REASONS.includes(reason) ? `registro.versions.reason.${reason}` : null;
}

export const LAND_SITUATION_MAX = 200;
export const KNOWN_CAUSES = [
  'catalogo_vacio', 'sin_cultivo', 'sin_numero_registro', 'unidad_no_comparable', 'catalogo_posterior',
  'registro_no_encontrado', 'periodo_gracia_uso', 'fecha_limite_venta_ausente', 'producto_suspendido',
  'estado_desconocido', 'usos_no_cargados', 'cultivo_no_mapeado', 'cultivo_ambiguo', 'sin_plaga',
  'plaga_no_mapeada', 'sin_dosis', 'dosis_maxima_desconocida', 'uso_ambiguo', 'plazo_no_interpretable',
  'cosecha_mismo_dia',
];
const KNOWN_RULES = ['producto_autorizado', 'producto_autorizado_cultivo', 'dosis_legal', 'plazo_seguridad'];
const KNOWN_MISSING = ['numero_registro', 'dosis', 'unidad_dosis', 'superficie_tratada_ha', 'cultivo_o_situacion', 'recintos_tratados',
  'aplicador', 'equipo', 'lote', 'cantidad_semilla_kg', 'cultivo', 'plaga', 'cultivo_sin_eppo'];
const KNOWN_ERRORS = [
  'situacion_tierra_invalid', 'land_situation_not_needed', 'record_withdrawn', 'record_in_submission',
  'legal_copy_missing', 'legal_copy_stale', 'record_not_found', 'ledger_unavailable', 'recintos_invalid', 'enclosures_not_needed',
  'motivo_invalid', 'record_manager_required', 'asesor_invalid', 'asesor_fecha_invalid', 'not_a_spraying',
];

/** Entity id the record routes take: the last segment of the record URN. */
export function entityIdOf(urn: string): string {
  const parts = (urn || '').split(':');
  return parts[parts.length - 1] || '';
}

/** Rows of the export answer; anything else (old backend, error body) is no rows. */
export function rowsOf(body: unknown): RegistroRow[] {
  const rows = (body as { registros?: unknown } | null)?.registros;
  return Array.isArray(rows) ? (rows as RegistroRow[]) : [];
}

/** What the register does not hold; an answer without it (an older backend) is unknown too. */
export function pendingOf(body: unknown): Pending {
  const b = body as { sin_registrar?: unknown; sin_completar?: unknown } | null;
  if (!Array.isArray(b?.sin_registrar) || !Array.isArray(b?.sin_completar)) return { kind: 'unknown' };
  return { kind: 'known', unregistered: b.sin_registrar, unfinished: b.sin_completar };
}

/** The file would leave something out, or that could not be checked: say so before downloading. */
export function warnBeforeExport(pending: Pending): boolean {
  return pending.kind === 'unknown' || pending.unregistered.length + pending.unfinished.length > 0;
}

const KNOWN_REGISTER_ERRORS = [
  'record_withdrawn', 'one_product_per_operation', 'rate_not_a_number', 'operation_date_missing', 'parcel_not_found',
  'sowing_not_found', 'product_not_found', 'product_not_crop_protection', 'product_name_missing',
];

/** i18n key of a failed registration of an operation. */
export function registerErrorKey(err: unknown): string {
  const e = err as { status?: number; body?: { detail?: { error?: unknown } } } | null;
  if (e?.status === 403) return 'registro.pending.error.forbidden';
  const code = e?.body?.detail?.error;
  return typeof code === 'string' && KNOWN_REGISTER_ERRORS.includes(code)
    ? `registro.pending.error.${code}` : 'registro.pending.error.generic';
}

export function reasonError(text: string): 'empty' | 'tooLong' | null {
  const value = (text || '').trim();
  if (!value) return 'empty';
  return value.length > REASON_MAX ? 'tooLong' : null;
}

export function missingOf(row: RegistroRow): string[] {
  return Array.isArray(row.faltan) ? row.faltan : [];
}

/** Everything the card lists as missing: what holds the record back and what it should also state. */
export function shownMissing(row: RegistroRow): string[] {
  return [...missingOf(row), ...(Array.isArray(row.avisos_registro) ? row.avisos_registro : [])];
}

/** The user can give the land situation only where the backend accepts it. */
export function needsLandSituation(row: RegistroRow): boolean {
  return row.estado_registro === 'vigente' && row.copia_legal === 'presente'
    && missingOf(row).includes('cultivo_o_situacion');
}

export function enclosuresOf(row: RegistroRow): ParcelEnclosure[] {
  return Array.isArray(row.recintos_parcela_detalle) ? row.recintos_parcela_detalle : [];
}

/** The user says which enclosures were treated only where the parcel has several. */
export function canChooseEnclosures(row: RegistroRow): boolean {
  return row.estado_registro === 'vigente' && row.copia_legal === 'presente' && enclosuresOf(row).length > 1;
}

/** The selection confirmed on this record (empty when there is none). */
export function confirmedEnclosures(row: RegistroRow): string[] {
  return row.recintos_confirmado_en && Array.isArray(row.recintos_sigpac) ? row.recintos_sigpac : [];
}

/** More hectares treated than the chosen enclosures cover (same rule as the backend). */
export function exceedsEnclosures(row: RegistroRow, chosen: string[]): boolean {
  const area = row.superficie_tratada_ha;
  if (typeof area !== 'number' || chosen.length === 0) return false;
  const areas = chosen.map((ref) => enclosuresOf(row).find((e) => e.referencia === ref)?.solape_ha);
  if (!areas.every((a): a is number => typeof a === 'number')) return false;
  return area > areas.reduce((sum, a) => sum + a, 0) + 0.01;
}

/** Same rule as the backend send gate: valid, complete and with a current legal copy. */
export function isSendable(row: RegistroRow): boolean {
  // A use of treated seed waits for SIEX `UsoSemillaTratada`, a record made in cue for its own SIEX block:
  // never sent as a treatment.
  return !isSeedUse(row) && !isDirect(row) && row.estado_registro === 'vigente' && row.copia_legal === 'presente'
    && row.validacion_estado === 'valido' && missingOf(row).length === 0;
}

export function landSituationError(text: string): 'empty' | 'tooLong' | null {
  const value = (text || '').trim();
  if (!value) return 'empty';
  if (value.length > LAND_SITUATION_MAX) return 'tooLong';
  return null;
}

export function validationKey(row: RegistroRow): string {
  return `registro.validation.${row.validacion_estado ?? 'none'}`;
}

export function causeKey(cause: string | null): string | null {
  if (!cause) return null;
  return KNOWN_CAUSES.includes(cause) ? `registro.cause.${cause}` : 'registro.cause.other';
}

export function ruleKey(rule: string): string {
  return KNOWN_RULES.includes(rule) ? `registro.rule.${rule}` : 'registro.rule.other';
}

export function missingKey(field: string): string {
  return KNOWN_MISSING.includes(field) ? `registro.missing.${field}` : 'registro.missing.other';
}

/** i18n key of a backend refusal of a completed field; a generic one for anything unknown. */
export function completionErrorKey(err: unknown): string {
  const code = (err as { error?: unknown } | null)?.error;
  return typeof code === 'string' && KNOWN_ERRORS.includes(code) ? `registro.error.${code}` : 'registro.error.generic';
}

/** Crop of the day, else the land situation, else nothing. */
export function cropOrSituation(row: RegistroRow): { kind: 'crop' | 'situation' | 'none'; text: string } {
  if (row.cultivo_nombre || row.cultivo_eppo) {
    const text = [row.cultivo_nombre, row.cultivo_eppo ? `(${row.cultivo_eppo})` : null].filter(Boolean).join(' ');
    return { kind: 'crop', text };
  }
  if (row.situacion_tierra) return { kind: 'situation', text: row.situacion_tierra };
  return { kind: 'none', text: '' };
}


// --- records made in cue without an operation (PND-747/748; Reg. (UE) 2023/564 annex rows 3 and 2) ---

export const DIRECT_SEED = 'tratamiento_semilla';
export const DIRECT_SPACE = 'espacio_cerrado';
export type DirectKind = 'semilla' | 'espacio';

/** A treatment of seed or of a closed space: a block of its own, never a treatment of a parcel. */
export function isDirect(row: { tipo_registro?: string | null }): boolean {
  return row.tipo_registro === DIRECT_SEED || row.tipo_registro === DIRECT_SPACE;
}

export const SEED_DOSE_UNITS = ['L/kg', 'kg/kg', 'L/t', 'kg/t', 'L/1000 seeds', 'kg/1000 seeds'];
export const SEED_QUANTITY_UNITS = ['kg', 't', 'semillas'];
export const SPACE_VOLUME_UNITS = ['L/m3', 'kg/m3'];
export const SPACE_SURFACE_UNITS = ['L/m2', 'kg/m2'];

export interface DirectForm {
  kind: DirectKind;
  /** Made when the form opens: a retry of the same request maps to the same record. */
  clave: string;
  dia: string;
  producto: string;
  numero_registro: string;
  dosis: string;
  unidad_dosis: string;
  observaciones: string;
  cultivo_mapa: string;
  cultivo_eppo: string;
  cultivo_nombre: string;
  // seed
  cantidad_tratada: string;
  unidad_cantidad: string;
  lote: string;
  explotacion_id: string;
  // closed space
  instalacion_id: string;
  medida: 'volumen' | 'superficie';
  dimension: string;
  situacion_tierra: string;
  bbch: string;
  aplicador_id: string;
  plaga: string;
  /** A ROMA number of the master, `EQUIPMENT_OTHER` for one described by hand, or nothing. */
  equipo: string;
  equipo_descripcion: string;
  eficacia: string;
}

export const EQUIPMENT_OTHER = '__other__';

/** A master list: `error` (it could not be read) is never the same as an empty one. */
export type MasterList<T> = { state: 'loading' | 'error'; items: [] } | { state: 'ready'; items: T[] };
export interface Applicator { id: number; nombre: string; activo: boolean }
export interface Equipment { numero: string; nombre: string }
export interface Masters { applicators: MasterList<Applicator>; equipment: MasterList<Equipment> }
export const LOADING_MASTERS: Masters = { applicators: { state: 'loading', items: [] }, equipment: { state: 'loading', items: [] } };

/** Only what the form shows: the rest of a person's data in the master (NIF) is never kept. */
export function applicatorsOf(body: unknown): Applicator[] {
  if (!Array.isArray(body)) throw new Error('applicator list is not a list');
  return body.flatMap((r) => (Number.isInteger(r?.id) ? [{ id: r.id, nombre: String(r.nombre || r.id), activo: r.activo !== false }] : []));
}

export function equipmentOf(body: unknown): Equipment[] {
  if (!Array.isArray(body)) throw new Error('equipment list is not a list');
  return body.flatMap((r) => (r?.numero_roma ? [{ numero: String(r.numero_roma), nombre: String(r.nombre || '') }] : []));
}

/** The fields the backend says it takes; an older one says nothing and would drop them without a word. */
export function offers(options: { campos?: unknown } | null, field: string): boolean {
  return Array.isArray(options?.campos) && options.campos.includes(field);
}

export function emptyDirectForm(kind: DirectKind, clave: string): DirectForm {
  return {
    kind, clave, dia: '', producto: '', numero_registro: '', dosis: '',
    unidad_dosis: kind === 'semilla' ? SEED_DOSE_UNITS[0] : SPACE_VOLUME_UNITS[0], observaciones: '',
    cultivo_mapa: '', cultivo_eppo: '', cultivo_nombre: '', cantidad_tratada: '', unidad_cantidad: SEED_QUANTITY_UNITS[0], lote: '',
    explotacion_id: '', instalacion_id: '', medida: 'volumen', dimension: '', situacion_tierra: '', bbch: '',
    aplicador_id: '', plaga: '', equipo: '', equipo_descripcion: '', eficacia: '',
  };
}

/** A positive number typed with a dot or a comma; null otherwise. */
export function positiveNumber(text: string): number | null {
  const value = Number(String(text ?? '').trim().replace(',', '.'));
  return String(text ?? '').trim() !== '' && Number.isFinite(value) && value > 0 ? value : null;
}

function filled(text: string): boolean {
  return Boolean((text || '').trim());
}

/** A crop of the MAPA catalogue, one per EPPO code (as the backend offers them). */
export interface MapaCrop { codigo: string; nombre: string; tipo: string | null; eppo: string | null }

function fold(text: string): string {
  return (text || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
}

/** The crops whose name or EPPO code holds what was typed (two letters at least), at most ``limit``. */
export function cropMatches(crops: MapaCrop[], query: string, limit = 50): MapaCrop[] {
  const wanted = fold(query.trim());
  if (wanted.length < 2) return [];
  return crops.filter((c) => fold(c.nombre).includes(wanted) || fold(c.eppo || '').includes(wanted)).slice(0, limit);
}

/** What the form does not let through, in its order; empty when it can be sent. The backend takes a record without
 * the number, the applicator or the pest (it says they are missing); the form asks for them. An applicator list that
 * could not be read does not stop the record: it is made without one, and says so. */
export function directFormErrors(form: DirectForm, can: { applicators: MasterList<Applicator>['state']; pest: boolean }): string[] {
  const out: string[] = [];
  if (!/^\d{4}-\d{2}-\d{2}$/.test(form.dia)) out.push('dia');
  if (!filled(form.producto)) out.push('producto');
  if (!filled(form.numero_registro)) out.push('numero_registro');
  if (positiveNumber(form.dosis) === null) out.push('dosis');
  if (form.kind === 'semilla') {
    if (!SEED_DOSE_UNITS.includes(form.unidad_dosis)) out.push('unidad_dosis');
    if (positiveNumber(form.cantidad_tratada) === null) out.push('cantidad_tratada');
    if (!filled(form.cultivo_mapa) && !filled(form.cultivo_nombre)) out.push('cultivo');
    if (!filled(form.explotacion_id)) out.push('explotacion');
  } else {
    const units = form.medida === 'volumen' ? SPACE_VOLUME_UNITS : SPACE_SURFACE_UNITS;
    if (!units.includes(form.unidad_dosis)) out.push('unidad_dosis');
    if (positiveNumber(form.dimension) === null) out.push('dimension');
    if (!filled(form.cultivo_mapa) && !filled(form.cultivo_nombre) && !filled(form.situacion_tierra)) {
      out.push('cultivo_o_situacion');
    }
    if (!filled(form.instalacion_id)) out.push('instalacion');
  }
  if (can.applicators !== 'error' && !filled(form.aplicador_id)) out.push('aplicador');
  if (can.pest && !filled(form.plaga)) out.push('plaga');
  return out;
}

/** Applicator, pest, equipment and efficacy as both requests carry them; what is empty is left out. */
export function detailsBody(form: Pick<DirectForm, 'aplicador_id' | 'plaga' | 'equipo' | 'equipo_descripcion' | 'eficacia'>): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  if (filled(form.aplicador_id)) body.aplicador_id = Number(form.aplicador_id);
  if (filled(form.plaga)) body.plaga = form.plaga.trim();
  if (form.equipo === EQUIPMENT_OTHER) {
    if (filled(form.equipo_descripcion)) body.equipo_descripcion = form.equipo_descripcion.trim();
  } else if (filled(form.equipo)) body.equipo_roma = form.equipo;
  if (filled(form.eficacia)) body.eficacia = form.eficacia;
  return body;
}

/** What can still be filled on a record made in cue; null where it cannot be completed (older backend included). */
export function directGaps(row: RegistroRow): { aplicador: boolean; plaga: boolean; equipo: boolean } | null {
  if (!isDirect(row) || row.equipo_descripcion === undefined) return null;
  if (row.estado_registro !== 'vigente' || row.copia_legal !== 'presente') return null;
  return { aplicador: !row.aplicador_nombre, plaga: !row.plaga, equipo: !row.equipo_roma && !row.equipo_descripcion };
}

/** A field missing on a record made in cue is completed here, not in field operations. */
export function directMissingKey(code: string): string {
  return ['aplicador', 'plaga', 'equipo'].includes(code) ? `registro.direct.field.${code}` : missingKey(code);
}

/** The request body; empty optional fields are left out. */
export function directBody(form: DirectForm): Record<string, unknown> {
  const body: Record<string, unknown> = {
    clave: form.clave, tipo: form.kind, dia: form.dia, producto: form.producto.trim(),
    dosis: positiveNumber(form.dosis), unidad_dosis: form.unidad_dosis,
  };
  const optional = (key: string, value: string) => { if (filled(value)) body[key] = value.trim(); };
  optional('numero_registro', form.numero_registro);
  optional('observaciones', form.observaciones);
  if (filled(form.cultivo_mapa)) {
    body.cultivo_mapa = form.cultivo_mapa;
    optional('cultivo_eppo', form.cultivo_eppo);
  } else optional('cultivo_nombre', form.cultivo_nombre);
  if (form.kind === 'semilla') {
    body.cantidad_tratada = positiveNumber(form.cantidad_tratada);
    body.unidad_cantidad = form.unidad_cantidad;
    optional('lote', form.lote);
    body.explotacion_id = form.explotacion_id;
  } else {
    body[form.medida === 'volumen' ? 'volumen_m3' : 'superficie_m2'] = positiveNumber(form.dimension);
    body.instalacion_id = form.instalacion_id;
    optional('situacion_tierra', form.situacion_tierra);
    optional('bbch', form.bbch);
  }
  return { ...body, ...detailsBody(form) };
}

const DIRECT_ERRORS = [
  'record_key_conflict', 'record_withdrawn', 'record_manager_required', 'instalacion_not_found', 'instalacion_invalid',
  'explotacion_not_found', 'cultivo_not_found', 'broker_unavailable', 'ledger_unavailable', 'unidad_dosis_invalid',
  'volumen_o_superficie', 'aplicador_not_found', 'record_changed', 'field_already_stated', 'record_in_submission',
];

/** i18n key of a refusal of the record; a generic one for anything else. */
export function directErrorKey(err: unknown): string {
  const code = (err as { error?: unknown } | null)?.error;
  return typeof code === 'string' && DIRECT_ERRORS.includes(code) ? `registro.direct.error.${code}` : 'registro.direct.error.generic';
}
