/**
 * The notebook's first steps, without React: which parcel the map points at, the ids the routes take, the
 * bodies the screen sends, and the sentence for each answer of the SIGPAC lookup.
 */

/** The declaration and enclosure routes take the module's short id: the last segment of the URN the API returns. */
export function shortId(urn: string | null | undefined): string {
  const s = String(urn ?? '');
  return s.slice(s.lastIndexOf(':') + 1);
}

/** The parcel selected on the map, or null when nothing (or something that is not a parcel) is selected. */
export function selectedParcel(viewer: { selectedEntityId?: string | null; selectedEntityType?: string | null } | null): string | null {
  if (!viewer?.selectedEntityId) return null;
  const type = viewer.selectedEntityType || viewer.selectedEntityId.split(':')[2];
  return type === 'AgriParcel' ? viewer.selectedEntityId : null;
}

/** A relationship as the API's key-values view gives it: the URN, or an object that holds it. */
export function linkedId(value: unknown): string | null {
  if (typeof value === 'string') return value || null;
  if (value && typeof value === 'object') {
    const v = value as Record<string, unknown>;
    const inner = v.object ?? v.value;
    return typeof inner === 'string' && inner ? inner : null;
  }
  return null;
}

/** A value of the key-values view that may still come wrapped. */
export function plain(value: unknown): unknown {
  if (value && typeof value === 'object' && !Array.isArray(value) && 'value' in (value as object)) {
    return (value as { value: unknown }).value;
  }
  return value;
}

/**
 * An area typed by a person: «1,82» or «1.82», more than zero, no thousands marks. `undefined` when empty (nothing
 * declared), `null` when it cannot be read: it is refused, never sent as nothing.
 */
export function readArea(text: string): number | null | undefined {
  const typed = text.trim();
  if (typed === '') return undefined;
  if (!/^\d+([.,]\d+)?$/.test(typed)) return null;
  const value = Number(typed.replace(',', '.'));
  return value > 0 ? value : null;
}

/** An area as the person would type it (no thousands marks, at most 2 decimals), to fill a field. */
export function areaInput(value: number, lang: string): string {
  const text = String(Math.round(value * 100) / 100);
  return (lang || 'es').startsWith('en') ? text : text.replace('.', ',');
}

export interface DeclarationDraft { campanya: string; cultivo: string; superficie: string }

export type DraftProblem = 'campaign_required' | 'crop_required' | 'area_invalid';

/** What is wrong with a new declaration before it is sent; the backend checks the same. */
export function draftProblems(d: DeclarationDraft): DraftProblem[] {
  const out: DraftProblem[] = [];
  const year = Number(d.campanya);
  if (!/^\d{4}$/.test(d.campanya.trim()) || year < 2000 || year > 2100) out.push('campaign_required');
  if (!d.cultivo.trim()) out.push('crop_required');
  if (readArea(d.superficie) === null) out.push('area_invalid');
  return out;
}

/** The body of POST /declaraciones: the parcel is the one chosen in step 1; the area only when typed. */
export function declarationBody(parcelId: string, d: DeclarationDraft): Record<string, unknown> {
  const body: Record<string, unknown> = { parcela_id: parcelId, campanya: Number(d.campanya), cultivo: d.cultivo.trim() };
  const area = readArea(d.superficie);
  if (area != null) body.superficie_ha = area;
  return body;
}

/** The recinto under a tap, as the SIGPAC lookup of the cadastral module summarises it. */
export interface EnclosureAt {
  reference: string;
  sigpacUse: string | null;
  areaHa: number | null;
  geometry: { type: string; coordinates: unknown };
  /** The tenant's parcel that already covers this recinto, when there is one. */
  inParcel?: string | null;
}

/** Why a tapped recinto cannot be added as it is; null when it can. */
export function tapProblem(e: EnclosureAt, already: string[]): 'multipolygon' | 'already_added' | null {
  if (e.geometry?.type !== 'Polygon') return 'multipolygon';
  if (already.includes(e.reference)) return 'already_added';
  return null;
}

/**
 * Which rows of a save were saved, refused, or not known. A row is saved only when the answer names it: by
 * ``results[].index`` (this module since the parent check) or by its ``id`` (older answers carry only the id). A
 * row named by neither is not known: it stays to be sent again, which is safe because it keeps its id.
 */
export function saveOutcome(rowIds: string[], res: any): { saved: number[]; failed: number[]; unknown: number[] } {
  const at = (entry: any): number => {
    if (Number.isInteger(entry?.index)) return entry.index;
    const id = typeof entry?.id === 'string' ? entry.id : '';
    return id ? rowIds.findIndex((r) => r === id || id.endsWith(`:${r}`)) : -1;
  };
  const savedAt = new Set((Array.isArray(res?.results) ? res.results : []).map(at).filter((i: number) => i >= 0));
  const failedAt = new Set((Array.isArray(res?.error_details) ? res.error_details : []).map(at).filter((i: number) => i >= 0));
  const out = { saved: [] as number[], failed: [] as number[], unknown: [] as number[] };
  rowIds.forEach((_, i) => {
    if (failedAt.has(i)) out.failed.push(i);
    else if (savedAt.has(i)) out.saved.push(i);
    else out.unknown.push(i);
  });
  return out;
}

/** The id an enclosure takes when it is picked: letters, digits and hyphens, as the module accepts. */
export function newEnclosureId(): string {
  const c = (globalThis as { crypto?: Crypto }).crypto;
  if (c?.randomUUID) return c.randomUUID();
  const bytes = new Uint8Array(16);
  if (c?.getRandomValues) c.getRandomValues(bytes);
  else for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

/**
 * The body of POST /recintos for a tapped recinto. The eligible area is a legal figure: only what the person
 * declares is sent (the SIGPAC area is offered, never filled in by itself); left empty, none is stored.
 */
export function tappedEnclosureBody(declaracionId: string, e: EnclosureAt, area: string, id?: string): Record<string, unknown> {
  const body: Record<string, unknown> = { declaracion_id: declaracionId, referencia_sigpac: e.reference, geometria: e.geometry };
  if (id) body.id = id;
  const value = readArea(area);
  if (value != null) body.superficie_admisible_ha = value;
  return body;
}

/**
 * The sentence key for a failed SIGPAC lookup; `advanced` opens the pasted-geometry form instead. No answer is
 * not the same as no access: the first asks to try again, the second says the lookup is not open here.
 */
export function lookupFailureKey(status: number, code?: string): { key: string; advanced: boolean } {
  if (status === 404 && code === 'no_enclosure') return { key: 'flow.tap.noEnclosure', advanced: false };
  if (status === 422 && code === 'outside_coverage') return { key: 'flow.tap.outsideCoverage', advanced: false };
  if (status === 0 || status >= 500) return { key: 'flow.tap.serviceDown', advanced: false };
  if (status === 401 || status === 403) return { key: 'flow.tap.noAccess', advanced: true };
  return { key: 'flow.tap.unavailable', advanced: true };
}

/** An enclosure that already has an eligible area cannot be left without one: it is removed instead. */
export function areaEmptiedProblem(stored: number | null | undefined, typed: string): boolean {
  return stored != null && typed.trim() === '';
}

/** Whether a point lies inside a GeoJSON Polygon or MultiPolygon (holes respected); null when there is no shape. */
export function pointInShape(point: [number, number], shape: unknown): boolean | null {
  const g = shape as { type?: string; coordinates?: any } | null;
  if (!g || !Array.isArray(g.coordinates)) return null;
  const inRing = (ring: number[][]): boolean => {
    let inside = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
      const [xi, yi] = ring[i];
      const [xj, yj] = ring[j];
      if ((yi > point[1]) !== (yj > point[1]) && point[0] < ((xj - xi) * (point[1] - yi)) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  };
  const inPolygon = (rings: number[][][]): boolean => inRing(rings[0]) && !rings.slice(1).some(inRing);
  if (g.type === 'Polygon') return inPolygon(g.coordinates);
  if (g.type === 'MultiPolygon') return g.coordinates.some(inPolygon);
  return null;
}

/**
 * A warning when the tapped recinto may not belong to the chosen parcel; it never stops the person.
 * Another parcel that already covers it says so; otherwise a tap outside the parcel's shape does.
 */
export function tapWarning(t: { e: EnclosureAt; at: [number, number] }, parcelUrn: string, parcelShape: unknown): 'other_parcel' | 'outside_parcel' | null {
  if (t.e.inParcel && t.e.inParcel !== parcelUrn) return 'other_parcel';
  if (t.e.inParcel === parcelUrn) return null;
  return pointInShape(t.at, parcelShape) === false ? 'outside_parcel' : null;
}

/** A number of hectares as the person's language writes it (a comma in Spanish), two decimals at most. */
export function hectares(value: number, lang: string): string {
  return value.toLocaleString(lang || 'es', { maximumFractionDigits: 2 });
}

/** The SIGPAC use with its name, «Tierra arable (TA)»; the bare code when its name is not known. */
export function sigpacUseLabel(code: string | null, name: (code: string) => string | null): string {
  if (!code) return '—';
  const n = name(code);
  return n ? `${n} (${code})` : code;
}

/** The cadastral module, which answers the SIGPAC lookup. */
export const CADASTRAL_MODULE_ID = 'catastro-spain';

/** Whether the organisation has the cadastral module: true, false, or null when that could not be read. */
export function cadastralInstalled(modules: unknown): boolean | null {
  if (!Array.isArray(modules)) return null;
  return modules.some((m) => m && typeof m === 'object' && (m as { id?: unknown }).id === CADASTRAL_MODULE_ID);
}

const fold = (text: string): string => text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').trim().toLowerCase();

/** Whether the declared crop and the parcel's differ, both being known: the SIEX document takes the parcel's. */
export function cropsDiffer(declared: string, parcelCrop: string): boolean {
  return Boolean(declared.trim() && parcelCrop.trim()) && fold(declared) !== fold(parcelCrop);
}
