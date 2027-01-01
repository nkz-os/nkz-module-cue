import React, { useCallback, useEffect, useRef, useState, useLayoutEffect } from 'react';
import { useTranslation, useViewerOptional } from '@nekazari/sdk';
import { Button, EmptyState, Spinner } from '@nekazari/ui-kit';
import { AlertCircle, AlertTriangle, CheckCircle, MapPin, Plus, Trash2 } from 'lucide-react';
import { currentScope, declaracionesApi, directApi, flowApi, managingOther } from '../services/cueApi';
import { shownFailure } from '../lib/failure';
import {
  DeclarationDraft, areaInput, cadastralInstalled, cropsDiffer, readArea, declarationBody, draftProblems, hectares, linkedId, plain, selectedParcel,
  saveOutcome, shortId, sigpacUseLabel, tapWarning, tappedEnclosureBody,
} from '../lib/declarationFlow';
import { useMapTapAvailable } from '../lib/useMapTap';
import { Tapped, panelMemory, tapSession, useTapSession } from '../lib/tapSession';
import { RecintoForm } from './RecintoForm';
import { CropPicker } from './DirectRecords';

type Load<T> = { state: 'loading' } | { state: 'error'; message: string } | { state: 'ready'; data: T };

/** One read, with its three states; the text of a failure is taken when it fails. */
function useLoad<T>(key: string | null, read: () => Promise<T>, failText: string, what: string): [Load<T> | null, () => void] {
  const [load, setLoad] = useState<Load<T> | null>(null);
  const [tick, setTick] = useState(0);
  const readRef = useRef(read);
  readRef.current = read;
  const failRef = useRef(failText);
  failRef.current = failText;
  useEffect(() => {
    if (!key) { setLoad(null); return undefined; }
    let live = true;
    setLoad({ state: 'loading' });
    readRef.current()
      .then((data) => { if (live) setLoad({ state: 'ready', data }); })
      .catch((err) => { if (live) setLoad({ state: 'error', message: shownFailure(err, failRef.current, what) }); });
    return () => { live = false; };
  }, [key, tick, what]);
  return [load, useCallback(() => setTick((n) => n + 1), [])];
}

/** The screen's language, for numbers: a comma in Spanish. */
function useLang(): string {
  const { i18n } = useTranslation('cue') as { i18n?: { language?: string } };
  return i18n?.language || 'es';
}

const asList = (data: any): any[] => (Array.isArray(data) ? data : data?.data || []);
const fieldClass = 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded px-3 py-2 w-full text-sm';
const labelClass = 'block text-sm font-medium text-nkz-text-secondary mb-1';
/** On a phone the open panel covers the map: it is closed while the person taps. */
const NARROW_PX = 640;

const Failure: React.FC<{ message: string; onRetry?: () => void; retry?: string }> = ({ message, onRetry, retry }) => (
  <div className="bg-nkz-danger-soft border border-nkz-danger/30 rounded p-3 space-y-2" role="alert">
    <div className="flex items-start gap-2">
      <AlertCircle className="h-5 w-5 text-nkz-danger-strong flex-shrink-0" />
      <span className="text-nkz-danger-strong text-sm">{message}</span>
    </div>
    {onRetry ? <Button variant="secondary" size="sm" className="w-full sm:w-auto" onClick={onRetry}>{retry}</Button> : null}
  </div>
);

const Warning: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <p className="text-sm text-nkz-warning-strong flex items-start gap-2" role="status">
    <AlertTriangle className="h-4 w-4 flex-shrink-0 mt-0.5" />
    <span>{children}</span>
  </p>
);

const Loading: React.FC<{ label: string }> = ({ label }) => (
  <div className="flex items-center gap-2 py-3 text-sm text-nkz-text-muted" role="status">
    <Spinner size="sm" />
    <span>{label}</span>
  </div>
);

const Step: React.FC<{ n: number; title: string; children: React.ReactNode }> = ({ n, title, children }) => (
  <section className="bg-nkz-surface border border-nkz-border rounded-lg p-3 space-y-3" aria-label={title}>
    <h3 className="text-sm font-semibold text-nkz-text-primary flex items-center gap-2">
      <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-nkz-accent-soft text-nkz-accent-strong text-xs">{n}</span>
      {title}
    </h3>
    {children}
  </section>
);

// ---- 1. The parcel --------------------------------------------------------------------------------------------

const ParcelByFarm: React.FC<{ farms: Load<any[]> | null; reloadFarms: () => void; onPick: (urn: string) => void }> = ({ farms, reloadFarms, onPick }) => {
  const { t } = useTranslation('cue');
  const [farm, setFarm] = useState('');
  const [parcels, reloadParcels] = useLoad(farm || null, () => flowApi.farmParcels(farm).then(asList), t('flow.parcel.loadError'), 'farm parcels not loaded');
  if (!farms || farms.state === 'loading') return <Loading label={t('flow.farm.loading')} />;
  if (farms.state === 'error') return <Failure message={farms.message} onRetry={reloadFarms} retry={t('flow.retry')} />;
  if (farms.data.length === 0) return <p className="text-sm text-nkz-text-muted">{t('flow.parcel.noFarms')}</p>;
  return (
    <div className="space-y-2">
      <label className={labelClass} htmlFor="flow-farm-pick">{t('flow.parcel.byFarm')}</label>
      <select id="flow-farm-pick" className={fieldClass} value={farm} onChange={(e) => setFarm(e.target.value)}>
        <option value="">{t('flow.farm.choose')}</option>
        {farms.data.map((f: any) => <option key={f.id} value={f.id}>{f.nombre || t('common.unnamed')}</option>)}
      </select>
      {!farm ? null
        : !parcels || parcels.state === 'loading' ? <Loading label={t('flow.parcel.loading')} />
          : parcels.state === 'error' ? <Failure message={parcels.message} onRetry={reloadParcels} retry={t('flow.retry')} />
            : parcels.data.length === 0 ? <p className="text-sm text-nkz-text-muted">{t('flow.parcel.noParcelsInFarm')}</p>
              : (
                <select id="flow-parcel-pick" className={fieldClass} value="" onChange={(e) => e.target.value && onPick(e.target.value)}>
                  <option value="">{t('flow.parcel.choose')}</option>
                  {parcels.data.map((p: any) => <option key={p.id} value={p.id}>{String(plain(p.name) || t('common.unnamed'))}</option>)}
                </select>
              )}
    </div>
  );
};

// ---- 2. Its farm ------------------------------------------------------------------------------------------------

const FarmOfParcel: React.FC<{
  parcelUrn: string; current: string | null; farms: Load<any[]> | null; reloadFarms: () => void; onLinked: (farmUrn: string) => void;
}> = ({ parcelUrn, current, farms, reloadFarms, onLinked }) => {
  const { t } = useTranslation('cue');
  const [open, setOpen] = useState(false);
  const [chosen, setChosen] = useState(current || '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => { setChosen(current || ''); setError(null); }, [current, parcelUrn]);
  useEffect(() => { setSaved(false); setOpen(false); }, [parcelUrn]);

  if (!farms || farms.state === 'loading') return <Loading label={t('flow.farm.loading')} />;
  if (farms.state === 'error') return <Failure message={farms.message} onRetry={reloadFarms} retry={t('flow.retry')} />;
  if (farms.data.length === 0) return <p className="text-sm text-nkz-text-muted">{t('flow.farm.none')}</p>;
  const currentFarm = farms.data.find((f: any) => f.id === current);
  const save = () => {
    setSaving(true); setError(null); setSaved(false);
    flowApi.linkFarm(parcelUrn, chosen)
      .then(() => { setSaved(true); setOpen(false); onLinked(chosen); })
      .catch((err) => setError(shownFailure(err, t('flow.farm.saveError'), 'farm link not saved')))
      .finally(() => setSaving(false));
  };
  if (current && !open) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-nkz-text-primary flex items-center gap-1">
          {saved ? <CheckCircle className="h-4 w-4 text-nkz-success-strong" /> : null}
          {t('flow.farm.current', { name: currentFarm?.nombre || t('common.unnamed') })}
        </p>
        <Button variant="ghost" size="sm" onClick={() => setOpen(true)}>{t('flow.farm.change')}</Button>
      </div>
    );
  }
  return (
    <div className="space-y-2">
      {current ? null : <p className="text-sm text-nkz-text-secondary">{t('flow.farm.notLinked')}</p>}
      <label className={labelClass} htmlFor="flow-farm-link">{t('flow.farm.label')}</label>
      <select id="flow-farm-link" className={fieldClass} value={chosen} onChange={(e) => setChosen(e.target.value)}>
        <option value="">{t('flow.farm.choose')}</option>
        {farms.data.map((f: any) => <option key={f.id} value={f.id}>{f.nombre || t('common.unnamed')}</option>)}
      </select>
      {error ? <Failure message={error} /> : null}
      <div className="flex flex-col flex-wrap gap-2 sm:flex-row">
        <Button className="w-full sm:w-auto" loading={saving} disabled={!chosen || chosen === current || saving} onClick={save}>{t('flow.farm.link')}</Button>
        {current ? <Button variant="ghost" className="w-full sm:w-auto" onClick={() => { setOpen(false); setChosen(current); }}>{t('common.cancel')}</Button> : null}
      </div>
    </div>
  );
};

// ---- 3. The declaration -----------------------------------------------------------------------------------------

/** Whether the parcel has a farm: without one, its declarations are in no farm's notebook (/serialize reads by farm). */
type FarmLink = 'linked' | 'unlinked' | 'unknown';

const NewDeclaration: React.FC<{ parcelUrn: string; parcelCrop: string; onCreated: (id: string) => void; onCancel?: () => void }> = ({ parcelUrn, parcelCrop, onCreated, onCancel }) => {
  const { t } = useTranslation('cue');
  const [draft, setDraft] = useState<DeclarationDraft>({ campanya: String(new Date().getFullYear()), cultivo: '', superficie: '' });
  // The crop is chosen in the MAPA catalogue (or typed when it is not there); only its name is stored, as before.
  const [crops] = useLoad('crop-options', () => directApi.options().then((o: any) => (Array.isArray(o?.cultivos) ? o.cultivos : [])), '', 'crop catalogue not loaded');
  const cropList = crops?.state === 'ready' ? crops.data : [];
  const [cropPick, setCropPick] = useState({ cultivo_mapa: '', cultivo_eppo: '', cultivo_nombre: '' });
  const chosenCrop = cropPick.cultivo_mapa
    ? cropList.find((c: any) => c.codigo === cropPick.cultivo_mapa && (c.eppo || '') === cropPick.cultivo_eppo)
    : null;
  const full: DeclarationDraft = { ...draft, cultivo: chosenCrop ? chosenCrop.nombre : cropPick.cultivo_nombre };
  const [tried, setTried] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const problems = draftProblems(full);
  const set = (k: keyof DeclarationDraft) => (e: React.ChangeEvent<HTMLInputElement>) => setDraft({ ...draft, [k]: e.target.value });
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    setTried(true);
    if (problems.length) return;
    setSaving(true); setError(null);
    flowApi.createDeclaration(declarationBody(parcelUrn, full))
      .then((created: any) => onCreated(created?.id))
      .catch((err) => setError(shownFailure(err, t('flow.declaration.saveError'), 'declaration not created')))
      .finally(() => setSaving(false));
  };
  const shown = (p: string) => tried && problems.includes(p as any);
  return (
    <form className="space-y-3 border-t border-nkz-border pt-3" onSubmit={submit} noValidate>
      <h4 className="text-sm font-medium text-nkz-text-primary">{t('flow.declaration.new')}</h4>
      <div>
        <label className={labelClass} htmlFor="flow-decl-campaign">{t('flow.declaration.campaign')} *</label>
        <input id="flow-decl-campaign" className={fieldClass} inputMode="numeric" value={draft.campanya} onChange={set('campanya')} aria-invalid={shown('campaign_required')} />
        {shown('campaign_required') ? <p className="text-xs text-nkz-danger-strong mt-1">{t('flow.declaration.campaignRequired')}</p> : null}
      </div>
      <div>
        <label className={labelClass} htmlFor="flow-decl-crop">{t('flow.declaration.crop')} *</label>
        <CropPicker crops={cropList} form={cropPick as any} set={(patch: any) => setCropPick((c) => ({ ...c, ...patch }))} inputId="flow-decl-crop" />
        {shown('crop_required') ? <p className="text-xs text-nkz-danger-strong mt-1">{t('flow.declaration.cropRequired')}</p> : null}
        {cropsDiffer(full.cultivo, parcelCrop) ? <Warning>{t('flow.declaration.cropDiffers', { crop: parcelCrop })}</Warning> : null}
      </div>
      <div>
        <label className={labelClass} htmlFor="flow-decl-area">{t('flow.declaration.area')}</label>
        <input id="flow-decl-area" className={fieldClass} inputMode="decimal" value={draft.superficie} onChange={set('superficie')} aria-invalid={shown('area_invalid')} />
        {shown('area_invalid') ? <p className="text-xs text-nkz-danger-strong mt-1">{t('flow.areaInvalid')}</p> : null}
      </div>
      {error ? <Failure message={error} /> : null}
      <div className="flex flex-col flex-wrap gap-2 sm:flex-row">
        <Button type="submit" className="w-full sm:w-auto" loading={saving} disabled={saving}>{t('flow.declaration.create')}</Button>
        {onCancel ? <Button type="button" variant="ghost" className="w-full sm:w-auto" onClick={onCancel}>{t('common.cancel')}</Button> : null}
      </div>
    </form>
  );
};

const DeclarationPick: React.FC<{ parcelUrn: string; parcelCrop: string; farmLink: FarmLink; chosen: string | null; locked: boolean; onChoose: (id: string | null) => void }> = ({ parcelUrn, parcelCrop, farmLink, chosen, locked, onChoose }) => {
  const { t } = useTranslation('cue');
  const [list, reload] = useLoad(parcelUrn, () => flowApi.declarations(parcelUrn).then(asList), t('flow.declaration.loadError'), 'declarations not loaded');
  const [creating, setCreating] = useState(false);
  const [copyNote, setCopyNote] = useState<string | null>(null);
  useEffect(() => {
    if (list?.state === 'ready' && list.data.length === 1 && !chosen) onChoose(list.data[0].id);
  }, [list, chosen, onChoose]);
  if (!list || list.state === 'loading') return <Loading label={t('flow.declaration.loading')} />;
  if (list.state === 'error') return <Failure message={list.message} onRetry={reload} retry={t('flow.retry')} />;
  const created = (id: string) => { setCreating(false); onChoose(id); reload(); };
  const duplicate = () => {
    // Kept as the tab did it before: the new campaign is asked for, the copy keeps parcel and crop.
    const year = window.prompt(t('declaration.newCampaignPrompt'), String(new Date().getFullYear() + 1));
    if (!year || !chosen) return;
    setCopyNote(null);
    declaracionesApi.duplicar(shortId(chosen), parseInt(year, 10))
      .then(() => { setCopyNote(t('declaration.duplicated')); reload(); })
      .catch((err) => setCopyNote(shownFailure(err, t('declaration.duplicateFailed'), 'declaration not copied')));
  };
  // Without a farm a new declaration would be in no notebook: it waits for step 2. When the farms could not be
  // read, whether the parcel has one is not known: it is said, not blocked.
  const blocked = farmLink === 'unlinked';
  const notice = blocked ? <Warning>{t('flow.declaration.needsFarm')}</Warning>
    : farmLink === 'unknown' ? <Warning>{t('flow.declaration.farmUnknown')}</Warning> : null;
  if (list.data.length === 0) {
    return (
      <div className="space-y-2">
        <p className="text-sm text-nkz-text-muted">{t('flow.declaration.none')}</p>
        {notice}
        {blocked || locked ? null : <NewDeclaration parcelUrn={parcelUrn} parcelCrop={parcelCrop} onCreated={created} />}
      </div>
    );
  }
  return (
    <div className="space-y-2">
      {notice}
      <label className={labelClass} htmlFor="flow-decl-pick">{t('flow.declaration.label')}</label>
      {/* While recintos are being tapped for a declaration, it cannot be changed under them. */}
      <select id="flow-decl-pick" className={fieldClass} value={chosen || ''} disabled={locked} onChange={(e) => onChoose(e.target.value || null)}>
        <option value="">{t('flow.declaration.choose')}</option>
        {list.data.map((d: any) => (
          <option key={d.id} value={d.id}>
            {`${plain(d.campaignYear) ?? '—'} · ${String(plain(d.declaredCrop) || t('flow.declaration.noCrop'))}`}
          </option>
        ))}
      </select>
      {(() => {
        const current = list.data.find((d: any) => d.id === chosen);
        const declared = current ? String(plain(current.declaredCrop) || '') : '';
        return cropsDiffer(declared, parcelCrop) ? <Warning>{t('flow.declaration.cropDiffers', { crop: parcelCrop })}</Warning> : null;
      })()}
      {copyNote ? <p className="text-sm text-nkz-text-secondary" role="status">{copyNote}</p> : null}
      {locked ? null : creating
        ? <NewDeclaration parcelUrn={parcelUrn} parcelCrop={parcelCrop} onCreated={created} onCancel={() => setCreating(false)} />
        : (
          <div className="flex flex-col flex-wrap gap-2 sm:flex-row">
            {blocked ? null : <Button variant="secondary" className="w-full sm:w-auto" leadingIcon={<Plus className="h-4 w-4" />} onClick={() => setCreating(true)}>{t('flow.declaration.new')}</Button>}
            {chosen ? <Button variant="ghost" className="w-full sm:w-auto" onClick={duplicate}>{t('declaration.duplicate')}</Button> : null}
          </div>
        )}
    </div>
  );
};

// ---- 4 and 5. Its recintos ----------------------------------------------------------------------------------------

const TappedCard: React.FC<{ p: Tapped; parcelUrn: string; parcelName: string; parcelShape: unknown; onArea: (v: string) => void; onDrop: () => void }> = ({ p, parcelUrn, parcelName, parcelShape, onArea, onDrop }) => {
  const { t } = useTranslation('cue');
  const lang = useLang();
  const id = `flow-tap-area-${p.e.reference}`;
  const useName = (code: string) => { const key = `flow.sigpacUses.${code}`; const n = t(key); return n === key ? null : n; };
  // For a manager on another organisation's farm, the lookup answers with the manager's own parcels: not said.
  const found = tapWarning(p, parcelUrn, parcelShape);
  const warning = found === 'other_parcel' && managingOther() ? null : found;
  const sigpacHa = p.e.areaHa != null ? hectares(p.e.areaHa, lang) : null;
  const unreadable = readArea(p.area) === null;
  return (
    <div className="border border-nkz-border rounded p-3 space-y-2 bg-nkz-surface-sunken">
      <div className="text-sm font-medium text-nkz-text-primary break-all">{p.e.reference}</div>
      <div className="text-xs text-nkz-text-muted">
        {t('flow.tap.use', { use: sigpacUseLabel(p.e.sigpacUse, useName) })}
        {sigpacHa ? ` · ${t('flow.tap.sigpacArea', { ha: sigpacHa })}` : ''}
      </div>
      {warning === 'other_parcel' ? <Warning>{t('flow.tap.otherParcel')}</Warning> : null}
      {warning === 'outside_parcel' ? <Warning>{t('flow.tap.outsideParcel', { name: parcelName })}</Warning> : null}
      <label className={labelClass} htmlFor={id}>{t('enclosures.eligibleArea')}</label>
      <input id={id} className={fieldClass} inputMode="decimal" value={p.area} onChange={(ev) => onArea(ev.target.value)} aria-invalid={unreadable} />
      {p.area.trim() === '' ? <p className="text-xs text-nkz-text-muted">{t('flow.tap.noDeclaredArea')}</p> : null}
      {unreadable ? <p className="text-xs text-nkz-danger-strong">{t('flow.areaInvalid')}</p> : null}
      <div className="flex flex-col flex-wrap gap-2 sm:flex-row">
        {sigpacHa ? <Button variant="secondary" size="sm" className="w-full sm:w-auto" onClick={() => onArea(areaInput(p.e.areaHa as number, lang))}>{t('flow.tap.useSigpacArea', { ha: sigpacHa })}</Button> : null}
        <Button variant="ghost" size="sm" className="w-full sm:w-auto" onClick={onDrop}>{t('flow.tap.drop')}</Button>
      </div>
    </div>
  );
};

const TapToAdd: React.FC<{ onDone: () => void; onAdvanced: () => void }> = ({ onDone, onAdvanced }) => {
  const { t } = useTranslation('cue');
  const viewer = useViewerOptional() as any;
  const session = useTapSession();
  // On a phone the open panel covers the map: a way back to it for the next recinto.
  const narrow = window.innerWidth < NARROW_PX && typeof viewer?.setRightPanelOpen === 'function';
  const [error, setError] = useState<string | null>(null);
  const { picked, saving } = session;
  const declShort = shortId(session.declUrn);
  const setPicked = (next: Tapped[]) => tapSession.update({ picked: next });
  // While this is on screen the tapping is seen here; the notice over the map is for when it is not.
  useLayoutEffect(() => tapSession.shownIn(), []);
  const unreadable = picked.some((p) => readArea(p.area) === null);

  // Another enclosure holds a row's id (one withdrawn since, for example): that row takes a new id, so trying
  // again saves it instead of failing the same way for ever.
  const renewConflicts = (rows: Tapped[], details: unknown): Tapped[] => {
    const at = new Set((Array.isArray(details) ? details : []).filter((d: any) => d?.error === 'id_conflict').map((d: any) => Number(d.index)));
    const decl = tapSession.get().declUrn || '';
    return rows.map((p, i) => (at.has(i) ? { ...p, id: tapSession.renewEnclosureId(decl, p.e.reference) } : p));
  };

  const save = () => {
    if (!tapSession.inScope()) return;
    setError(null);
    const id = tapSession.get().id;
    // The answer of a save for a tapping that ended meanwhile (another organisation, a new tapping) is not shown.
    const mine = () => tapSession.get().id === id && tapSession.inScope();
    tapSession.update({ saving: true });
    const rows = picked.map((p) => tappedEnclosureBody(declShort, p.e, p.area, p.id));
    const single = rows.length === 1;
    const call = single ? flowApi.createEnclosure(rows[0]) : flowApi.createEnclosures(rows);
    call
      .then((res: any) => {
        if (!mine()) return;
        // Saved only what the answer names: one enclosure answers with its entity (an id), a batch with its rows.
        const outcome = single
          ? (typeof res?.id === 'string' ? { saved: [0], failed: [], unknown: [] } : { saved: [], failed: [], unknown: [0] })
          : saveOutcome(picked.map((p) => p.id), res);
        const cur = tapSession.get();
        const savedNow = outcome.saved.map((i) => picked[i].e.reference);
        const saved = [...cur.saved, ...savedNow];
        const stay = new Set([...outcome.failed, ...outcome.unknown]);
        if (stay.size) {
          // The ones refused or not known stay, to try again (with the same id: never saved twice); the saved ones
          // are not sent again.
          const kept = renewConflicts(picked, res?.error_details).filter((_, i) => stay.has(i));
          tapSession.update({ saving: false, saved, picked: kept, present: [...cur.present, ...savedNow] });
          setError([
            outcome.failed.length ? t('flow.tap.someFailed', { n: outcome.failed.length }) : '',
            outcome.unknown.length ? t('flow.tap.notKnown', { n: outcome.unknown.length }) : '',
          ].filter(Boolean).join(' '));
        } else {
          tapSession.stop({ saved });
          onDone();
        }
      })
      .catch((err) => {
        if (!mine()) return;
        const details = (err as any)?.error === 'id_conflict' ? [{ index: 0, error: 'id_conflict' }] : (err as any)?.error_details;
        tapSession.update({ saving: false, picked: renewConflicts(picked, details) });
        setError(shownFailure(err, t('enclosures.saveError'), 'enclosures not created'));
      });
  };

  return (
    <div className="space-y-2 border border-nkz-accent-base rounded p-3" aria-live="polite">
      <p className="text-sm text-nkz-text-primary flex items-start gap-2">
        <MapPin className="h-4 w-4 flex-shrink-0 text-nkz-accent-strong" />
        <span>{picked.length ? t('flow.tap.more') : t('flow.tap.prompt')}</span>
      </p>
      <p className="text-xs text-nkz-text-muted">{t('flow.tap.cadastralHint')}</p>
      {session.busy ? <Loading label={t('flow.tap.looking')} /> : null}
      {session.notice ? <Warning>{t(session.notice.key, session.notice.params)}</Warning> : null}
      {session.advanced
        ? <Button variant="secondary" className="w-full sm:w-auto" disabled={saving} onClick={onAdvanced}>{t('flow.advanced')}</Button>
        : null}
      {picked.map((p, i) => (
        <TappedCard key={p.e.reference} p={p} parcelUrn={session.parcelUrn || ''} parcelName={session.parcelName} parcelShape={session.parcelGeometry}
          onArea={(v) => setPicked(picked.map((x, j) => (j === i ? { ...x, area: v } : x)))}
          onDrop={() => setPicked(picked.filter((_, j) => j !== i))} />
      ))}
      {error ? <Failure message={error} /> : null}
      <div className="flex flex-col flex-wrap gap-2 sm:flex-row">
        {narrow ? (
          <Button variant="secondary" className="w-full sm:w-auto" leadingIcon={<MapPin className="h-4 w-4" />} disabled={saving} onClick={() => viewer.setRightPanelOpen(false)}>
            {picked.length ? t('flow.tap.another') : t('flow.tap.toMap')}
          </Button>
        ) : null}
        <Button className="w-full sm:w-auto" disabled={!picked.length || saving || unreadable} loading={saving} onClick={save}>
          {picked.length > 1 ? t('flow.tap.confirmMany', { n: picked.length }) : t('flow.tap.confirmOne')}
        </Button>
        <Button variant="ghost" className="w-full sm:w-auto" disabled={saving} onClick={() => { tapSession.stop({ saved: session.saved }); onDone(); }}>{t('common.cancel')}</Button>
      </div>
    </div>
  );
};

const RemoveConfirm: React.FC<{ reference: string; busy: boolean; error: string | null; onCancel: () => void; onConfirm: () => void }> = ({ reference, busy, error, onCancel, onConfirm }) => {
  const { t } = useTranslation('cue');
  return (
    <div className="border border-nkz-danger/30 bg-nkz-danger-soft rounded p-3 space-y-2" role="alertdialog" aria-label={t('flow.remove.title')}>
      <p className="text-sm text-nkz-text-primary">{t('flow.remove.question', { ref: reference })}</p>
      {error ? <p className="text-sm text-nkz-danger-strong">{error}</p> : null}
      <div className="flex flex-col flex-wrap gap-2 sm:flex-row">
        <Button variant="danger" className="w-full sm:w-auto" loading={busy} disabled={busy} onClick={onConfirm}>{t('flow.remove.confirm')}</Button>
        <Button variant="ghost" className="w-full sm:w-auto" disabled={busy} onClick={onCancel}>{t('common.cancel')}</Button>
      </div>
    </div>
  );
};

const Enclosures: React.FC<{ declUrn: string; parcelUrn: string; parcelName: string; parcelShape: unknown; cadastral: boolean | null }> = ({ declUrn, parcelUrn, parcelName, parcelShape, cadastral }) => {
  const { t } = useTranslation('cue');
  const lang = useLang();
  const viewer = useViewerOptional() as any;
  const session = useTapSession();
  const declShort = shortId(declUrn);
  const [list, reload] = useLoad(declShort, () => flowApi.enclosures(declShort).then(asList), t('declaration.enclosuresLoadError'), 'enclosures not loaded');
  const mapHere = useMapTapAvailable();
  const tapping = session.active && session.declUrn === declUrn && session.scope === currentScope();
  const [mode, setMode] = useState<'list' | 'advanced' | 'edit'>('list');
  const [editing, setEditing] = useState<any>(null);
  const [removing, setRemoving] = useState<any>(null);
  const [removeBusy, setRemoveBusy] = useState(false);
  const [removeError, setRemoveError] = useState<string | null>(null);
  // The recintos just saved by tapping: confirmed in words, and kept in the list until the list read brings them, so
  // a list read a moment behind the save never says there are none. Kept by the session, so the panel mounted again
  // still says it.
  const justSaved = !session.active && session.scope === currentScope() && session.last?.declUrn === declUrn ? session.last.saved : [];
  // The shapes drawn on the map are this declaration's: gone with it.
  useEffect(() => () => { window.dispatchEvent(new CustomEvent('cue:recintos-cleared')); }, []);

  useEffect(() => {
    if (list?.state === 'ready') {
      window.dispatchEvent(new CustomEvent('cue:recintos-updated', { detail: { enclosures: list.data, selectedId: null } }));
    }
  }, [list]);
  const back = () => { setMode('list'); setEditing(null); reload(); };
  if (mode === 'advanced' || mode === 'edit') {
    return <RecintoForm key={editing?.id || 'new'} declaracionId={declShort} recinto={mode === 'edit' ? { ...editing, id: shortId(editing.id) } : undefined} onSaved={() => back()} />;
  }
  const present = list?.state === 'ready' ? list.data.map((r: any) => r.sigpacReference || r.referencia_sigpac).filter(Boolean) : [];
  const notYetListed = justSaved.filter((ref) => !present.includes(ref));
  const rows: any[] = list?.state === 'ready' ? [...list.data, ...notYetListed.map((ref) => ({ sigpacReference: ref, pending: true }))] : [];
  const startTapping = () => {
    tapSession.start({ parcelUrn, parcelName, parcelGeometry: parcelShape, declUrn, present: [...present, ...notYetListed] });
    if (window.innerWidth < NARROW_PX) viewer?.setRightPanelOpen?.(false);
  };
  const remove = () => {
    setRemoveBusy(true); setRemoveError(null);
    flowApi.removeEnclosure(shortId(removing.id))
      .then(() => { setRemoving(null); reload(); })
      .catch((err) => setRemoveError(shownFailure(err, t('flow.remove.error'), 'enclosure not removed')))
      .finally(() => setRemoveBusy(false));
  };
  const canTap = mapHere && cadastral !== false;

  return (
    <div className="space-y-3">
      {tapping
        ? <TapToAdd onDone={back} onAdvanced={() => { tapSession.stop({ saved: session.saved }); setMode('advanced'); }} />
        : (
          <div className="flex flex-col flex-wrap gap-2 sm:flex-row">
            {canTap
              ? <Button className="w-full sm:w-auto" leadingIcon={<MapPin className="h-4 w-4" />} onClick={startTapping}>{t('flow.tap.start')}</Button>
              : <p className="text-sm text-nkz-text-muted">{cadastral === false ? t('flow.tap.noCadastral') : t('flow.tap.noMap')}</p>}
            <Button variant="ghost" className="w-full sm:w-auto" onClick={() => setMode('advanced')}>{t('flow.advanced')}</Button>
          </div>
        )}
      {justSaved.length && !tapping ? (
        <p className="text-sm text-nkz-success-strong flex items-start gap-2" role="status">
          <CheckCircle className="h-4 w-4 flex-shrink-0" />
          <span>{justSaved.length > 1 ? t('flow.tap.savedMany', { n: justSaved.length }) : t('flow.tap.savedOne', { ref: justSaved[0] })}</span>
        </p>
      ) : null}
      {!list || list.state === 'loading' ? <Loading label={t('flow.enclosures.loading')} />
        : list.state === 'error' ? <Failure message={list.message} onRetry={reload} retry={t('flow.retry')} />
          : rows.length === 0 ? (tapping ? null : <EmptyState title={t('declaration.noEnclosures')} description={t('flow.enclosures.emptyHint')} />)
            : (
              <ul className="space-y-2" aria-label={t('enclosures.count', { n: rows.length })}>
                {rows.map((r: any, i: number) => {
                  const ref = r.sigpacReference || r.referencia_sigpac || t('declaration.enclosureNumber', { n: i + 1 });
                  return (
                    <li key={r.id || `pending-${ref}`} className="border border-nkz-border rounded p-3 space-y-2">
                      <div className="text-sm font-medium text-nkz-text-primary break-all">{ref}</div>
                      {r.pending ? <div className="text-xs text-nkz-text-muted">{t('flow.tap.savedPending')}</div> : null}
                      {r.pending ? null : <div className="text-xs text-nkz-text-muted">
                        {r.superficie_admisible_ha != null
                          ? t('declaration.eligibleHectares', { ha: hectares(Number(r.superficie_admisible_ha), lang) })
                          : t('declaration.noArea')}
                      </div>}
                      {r.pending ? null : removing?.id === r.id
                        ? <RemoveConfirm reference={ref} busy={removeBusy} error={removeError} onCancel={() => { setRemoving(null); setRemoveError(null); }} onConfirm={remove} />
                        : tapping ? null : (
                          <div className="flex flex-col flex-wrap gap-2 sm:flex-row">
                            <Button variant="secondary" size="sm" className="w-full sm:w-auto" onClick={() => { window.dispatchEvent(new CustomEvent('cue:recinto-selected', { detail: { selectedId: r.id } })); setEditing(r); setMode('edit'); }}>{t('common.edit')}</Button>
                            <Button variant="ghost" size="sm" className="w-full sm:w-auto" leadingIcon={<Trash2 className="h-4 w-4" />} onClick={() => { setRemoving(r); setRemoveError(null); }}>{t('flow.remove.button')}</Button>
                          </div>
                        )}
                    </li>
                  );
                })}
              </ul>
            )}
    </div>
  );
};

// ---- The flow -----------------------------------------------------------------------------------------------------

export const DeclarationFlow: React.FC = () => {
  const { t } = useTranslation('cue');
  const viewer = useViewerOptional() as any;
  const session = useTapSession();
  // Taps and choices kept for another organisation or person are not this one's (they are emptied just after).
  const sessionOk = session.scope === '' || session.scope === currentScope();
  useEffect(() => { tapSession.inScope(); });
  const active = session.active && sessionOk;
  // A manager on another organisation's farm chooses the parcel by farm: the map shows the manager's own parcels.
  const managing = managingOther();
  const mapParcel = managing ? null : selectedParcel(viewer);
  // Kept across the host mounting the panel again (on a phone it closes for each tap).
  const [pickedParcel, setPickedParcelState] = useState<string | null>(() => panelMemory.pickedParcel());
  const setPickedParcel = (urn: string | null) => { panelMemory.setPickedParcel(urn); setPickedParcelState(urn); };
  // While recintos are being tapped, and after, until the map selects something else, the flow stays on the parcel
  // and declaration they are for, whatever the taps selected (a tap on a neighbouring parcel selects it in the host).
  const held = !session.active && sessionOk ? session.last : null;
  const parcelUrn = active ? session.parcelUrn : held ? held.parcelUrn : (mapParcel || pickedParcel);
  const [parcel, reloadParcel] = useLoad(parcelUrn, () => flowApi.parcel(parcelUrn as string), t('flow.parcel.loadError'), 'parcel not loaded');
  const [farms, reloadFarms] = useLoad('farms', () => flowApi.farms().then(asList), t('flow.farm.loadError'), 'farms not loaded');
  // Whether the organisation has the cadastral module; a failed read is "not known", never "not installed".
  const [modules] = useLoad('modules', () => flowApi.modules(), '', 'modules not read');
  const cadastral = modules?.state === 'ready' ? cadastralInstalled(modules.data) : null;
  const [declChoice, setDeclChoiceState] = useState<string | null>(() => panelMemory.declChoice());
  const setDeclChoice = useCallback((urn: string | null) => { panelMemory.setDeclChoice(urn); setDeclChoiceState(urn); }, []);
  const declUrn = active ? session.declUrn : held ? held.declUrn : declChoice;
  // The farm just linked, shown at once: reading the parcel again would remount every step below it.
  const [linkedNow, setLinkedNow] = useState<string | null>(null);
  // Another parcel: its own declaration is chosen afresh (not when the panel is only mounted again).
  const shownParcel = useRef(parcelUrn);
  useEffect(() => {
    if (shownParcel.current === parcelUrn) return;
    shownParcel.current = parcelUrn;
    setDeclChoice(null); setLinkedNow(null);
  }, [parcelUrn, setDeclChoice]);
  // The declaration tapped for stays chosen after the tapping.
  useEffect(() => { if (declUrn && declUrn !== declChoice && (active || held)) setDeclChoice(declUrn); }, [declUrn]); // eslint-disable-line react-hooks/exhaustive-deps
  const chooseDecl = useCallback((id: string | null) => {
    // Still on the parcel tapped for, now with another declaration: what was saved was for the other one.
    const last = tapSession.get().last;
    if (last) tapSession.update({ last: id ? { ...last, declUrn: id, saved: [] } : null });
    setDeclChoice(id);
  }, [setDeclChoice]);

  const currentFarm = parcel?.state === 'ready' ? (linkedNow || linkedId(parcel.data?.hasAgriFarm)) : null;
  const farmLink: FarmLink = currentFarm ? 'linked' : farms?.state === 'ready' ? 'unlinked' : 'unknown';
  const parcelName = parcel?.state === 'ready' ? String(plain(parcel.data?.name) || t('common.unnamed')) : '';

  return (
    <div className="space-y-3">
      <Step n={1} title={t('flow.parcel.title')}>
        {!parcelUrn
          ? (
            <div className="space-y-3">
              <EmptyState icon={<MapPin className="h-6 w-6" />} title={t('flow.parcel.selectOnMap')} description={t('flow.parcel.selectOnMapHint')} />
              <ParcelByFarm farms={farms} reloadFarms={reloadFarms} onPick={setPickedParcel} />
            </div>
          )
          : !parcel || parcel.state === 'loading' ? <Loading label={t('flow.parcel.loading')} />
            : parcel.state === 'error' ? <Failure message={parcel.message} onRetry={reloadParcel} retry={t('flow.retry')} />
              : (
                <div className="space-y-1">
                  <div className="text-base font-medium text-nkz-text-primary break-words">{parcelName}</div>
                  {mapParcel === parcelUrn ? <p className="text-xs text-nkz-text-muted">{t('flow.parcel.fromMap')}</p>
                    : active ? null
                      : <Button variant="ghost" size="sm" className="w-full sm:w-auto" onClick={() => { tapSession.stop(); setPickedParcel(null); }}>{t('flow.parcel.another')}</Button>}
                </div>
              )}
      </Step>
      {parcel?.state === 'ready' && parcelUrn ? (
        <>
          <Step n={2} title={t('flow.farm.title')}>
            <FarmOfParcel parcelUrn={parcelUrn} current={currentFarm} farms={farms} reloadFarms={reloadFarms} onLinked={setLinkedNow} />
          </Step>
          <Step n={3} title={t('flow.declaration.title')}>
            <DeclarationPick parcelUrn={parcelUrn} parcelCrop={String(plain(parcel.data?.cropType) || '')} farmLink={farmLink} chosen={declUrn} locked={active} onChoose={chooseDecl} />
          </Step>
          {declUrn ? (
            <Step n={4} title={t('flow.enclosures.title')}>
              <Enclosures key={declUrn} declUrn={declUrn} parcelUrn={parcelUrn} parcelName={parcelName} parcelShape={parcel.data?.location} cadastral={cadastral} />
            </Step>
          ) : null}
        </>
      ) : null}
    </div>
  );
};
