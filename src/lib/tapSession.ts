import { useSyncExternalStore } from 'react';
import { newEnclosureId, type EnclosureAt } from './declarationFlow';
import { accountScope, currentScope, onScopeChange } from '../services/cueApi';

/**
 * Adding recintos by tapping the map. It lives outside the panel: on a phone the open panel covers the map, and
 * the host removes the panel's content when it closes, so the tapping goes on from the map layer (always mounted)
 * and the panel, opened again, finds the recintos already tapped.
 */
/** A picked enclosure. ``id`` is the one of that enclosure for that declaration (see ``tapSession.enclosureId``): a
 * save sent again, its first answer lost, finds it saved instead of saving it twice. */
export interface Tapped { e: EnclosureAt; area: string; at: [number, number]; id: string }

/** What the last tapping was for, kept after it ends so the panel opened again stays on it. */
export interface LastWork {
  parcelUrn: string;
  declUrn: string;
  /** The recintos it saved, confirmed in words until the next tapping. */
  saved: string[];
}

export interface TapSession {
  /** Grows with each tapping started: an answer for an older one is dropped. */
  id: number;
  /** The organisation (the managed one, if any) and person it is for: anything else empties it. */
  scope: string;
  active: boolean;
  parcelUrn: string | null;
  parcelName: string;
  parcelGeometry: unknown;
  declUrn: string | null;
  present: string[];
  picked: Tapped[];
  /** Saved in this tapping already (a batch that partly failed): not sent again. */
  saved: string[];
  busy: boolean;
  saving: boolean;
  notice: { key: string; params?: Record<string, unknown> } | null;
  /** The lookup cannot be reached here: the panel offers the pasted-geometry form. */
  advanced: boolean;
  /** When the map was last pressed (ms): a selection that follows a press is the tap's, not a choice elsewhere. */
  pressedAt: number;
  last: LastWork | null;
}

const idle = {
  active: false, parcelUrn: null, parcelName: '', parcelGeometry: null, declUrn: null, present: [], picked: [], saved: [],
  busy: false, saving: false, notice: null, advanced: false, pressedAt: 0,
};

let state: TapSession = { ...idle, id: 0, last: null, scope: '' };
/**
 * One id per enclosure and declaration, kept for the life of the page in this organisation and person, not only
 * while picked: dropping a card, cancelling, or tapping it again after a save whose answer was lost still sends
 * the same id, so the module finds it saved instead of storing it twice.
 */
const enclosureIds = new Map<string, string>();
let enclosureIdsScope = '';
function idKey(declUrn: string, reference: string): string {
  if (enclosureIdsScope !== currentScope()) { enclosureIds.clear(); enclosureIdsScope = currentScope(); }
  return `${declUrn}|${reference}`;
}
/** How many tapping views the panel shows now; none while active means the notice over the map must show. */
let shown = 0;
const listeners = new Set<() => void>();
const notify = () => listeners.forEach((l) => l());

function set(next: TapSession): void {
  state = next;
  notify();
}

export const tapSession = {
  get: (): TapSession => state,
  subscribe: (l: () => void): (() => void) => { listeners.add(l); return () => { listeners.delete(l); }; },
  start: (p: { parcelUrn: string; parcelName: string; parcelGeometry: unknown; declUrn: string; present: string[] }): void =>
    set({ ...idle, ...p, active: true, id: state.id + 1, last: null, scope: currentScope() }),
  update: (patch: Partial<TapSession>): void => set({ ...state, ...patch }),
  /** The id of this enclosure for this declaration (the same every time it is picked). */
  enclosureId: (declUrn: string, reference: string): string => {
    const key = idKey(declUrn, reference);
    let id = enclosureIds.get(key);
    if (!id) { id = newEnclosureId(); enclosureIds.set(key, id); }
    return id;
  },
  /** A new id, when the module says another enclosure holds the old one (one withdrawn since, for example). */
  renewEnclosureId: (declUrn: string, reference: string): string => {
    const id = newEnclosureId();
    enclosureIds.set(idKey(declUrn, reference), id);
    return id;
  },
  /**
   * Ends the tapping. `keep` leaves the panel on the same parcel and declaration (with what was saved); without it
   * (another parcel chosen elsewhere) the panel follows the map.
   */
  stop: (keep?: { saved?: string[] }): void => {
    if (!state.active && !keep) { if (state.last) set({ ...state, last: null }); return; }
    const last = keep && state.active && state.parcelUrn && state.declUrn
      ? { parcelUrn: state.parcelUrn, declUrn: state.declUrn, saved: keep.saved || [] }
      : keep ? state.last : null;
    set({ ...idle, id: state.id, last, scope: last ? state.scope : '' });
  },
  /**
   * Whether the tapping (and what it keeps) is still for the organisation and person the calls go to now; when not,
   * it is emptied and ended, so nothing tapped for one is ever saved to another.
   */
  inScope: (): boolean => {
    if (!state.active && !state.last) return true;
    if (state.scope === currentScope()) return true;
    console.warn('[cue] tapping ended: the organisation or the person changed');
    set({ ...idle, id: state.id + 1, last: null, scope: '' });
    return false;
  },
  /** A tapping view in the panel, counted while mounted. */
  shownIn: (): (() => void) => {
    shown += 1; notify();
    return () => { shown -= 1; notify(); };
  },
};

/** The tapping session, read by the panel and by the map layer. */
export function useTapSession(): TapSession {
  return useSyncExternalStore(tapSession.subscribe, tapSession.get, tapSession.get);
}

/** Whether the panel shows the tapping now. */
export function useTappingShown(): boolean {
  return useSyncExternalStore(tapSession.subscribe, () => shown > 0, () => shown > 0);
}

export interface GestorMemory { tenant: string | null; farmName: string | null; view: 'dashboard' | 'farm' }

/**
 * What the panel keeps across the host mounting it again (on a phone it closes for each tap): the tab, the parcel
 * chosen by farm, the declaration chosen, and the farm a manager is working on.
 */
// The choices are kept for the organisation they were made in (the managed one, if any) and the person; the farm a
// manager works on, for the person and the organisation they signed in with. Read under another, they are empty.
const memory = {
  tab: null as string | null,
  choices: { scope: '', pickedParcel: null as string | null, declChoice: null as string | null },
  gestor: { scope: '', value: null as GestorMemory | null },
};
const choices = () => {
  const scope = currentScope();
  if (memory.choices.scope !== scope) memory.choices = { scope, pickedParcel: null, declChoice: null };
  return memory.choices;
};
export const panelMemory = {
  tab: (): string | null => memory.tab,
  setTab: (tab: string): void => { memory.tab = tab; },
  pickedParcel: (): string | null => choices().pickedParcel,
  setPickedParcel: (urn: string | null): void => { choices().pickedParcel = urn; },
  declChoice: (): string | null => choices().declChoice,
  setDeclChoice: (urn: string | null): void => { choices().declChoice = urn; },
  gestor: (): GestorMemory | null => (memory.gestor.scope === accountScope() ? memory.gestor.value : null),
  setGestor: (g: GestorMemory | null): void => { memory.gestor = { scope: accountScope(), value: g }; },
  /** For tests: a fresh page. */
  reset: (): void => {
    memory.tab = null;
    memory.choices = { scope: '', pickedParcel: null, declChoice: null };
    memory.gestor = { scope: '', value: null };
  },
};

// A manager moving to another farm ends any tapping at once, also one with a lookup or a save on its way.
onScopeChange(() => { tapSession.inScope(); });
