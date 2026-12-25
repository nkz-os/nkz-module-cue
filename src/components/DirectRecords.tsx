import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from '@nekazari/sdk';
import type { UsedProduct } from '@nekazari/product-picker';
import { ProductPicker, useCatalogue } from '@nekazari/product-picker/react';
import { AlertCircle, Loader2, Plus } from 'lucide-react';
import { catalogosApi, directApi, maestrosApi } from '../services/cueApi';
import { loadUsedProducts, productStore } from '../lib/productCatalogue';
import {
  DirectForm, DirectKind, RegistroRow, SEED_DOSE_UNITS, SEED_QUANTITY_UNITS, SPACE_SURFACE_UNITS, SPACE_VOLUME_UNITS,
  directBody, directErrorKey, directFormErrors, emptyDirectForm, isDirect, shownMissing, DIRECT_SEED,
  MapaCrop, cropMatches, Applicator, EFFICACY_VALUES, EQUIPMENT_OTHER, LOADING_MASTERS, MasterList, Masters, applicatorsOf, detailsBody,
  directGaps, directMissingKey, efficacyKey, entityIdOf, equipmentOf, offers,
} from '../lib/registro';

const BUTTON = 'px-2.5 py-1.5 text-xs bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded hover:bg-nkz-surface-sunken flex items-center gap-1 disabled:opacity-50';
const INPUT = 'border border-nkz-border-strong rounded px-2.5 py-1.5 text-sm bg-nkz-surface';

interface Place { id: string; tipo?: string; nombre: string | null; categoria?: string[] }
const PRIMARY = 'px-3 py-1.5 text-sm font-medium bg-nkz-accent-base text-nkz-text-on-accent rounded hover:bg-nkz-accent-strong flex items-center gap-1.5 disabled:opacity-50';

/** `campos`: the fields the backend takes; absent from older backends. */
export interface DirectOptions { instalaciones: Place[]; explotaciones: Place[]; cultivos: MapaCrop[]; campos?: string[] }

/** The form being filled, kept by the main panel: going to the masters and back loses nothing typed. */
export interface DirectDraft { form: DirectForm | null; setForm: (form: DirectForm | null) => void; openMasters: () => void }

function newKey(): string {
  return crypto.randomUUID();
}

const helpId = (id: string) => `${id}-help`;

/** `help`: a line under the field; the control points at it with `aria-describedby={helpId(id)}`. */
const Field: React.FC<{ id: string; label: string; help?: string; children: React.ReactNode }> = ({ id, label, help, children }) => (
  <div className="flex flex-col gap-1">
    <label className="text-xs font-medium text-nkz-text-secondary" htmlFor={id}>{label}</label>
    {children}
    {help && <span id={helpId(id)} className="text-xs text-nkz-text-secondary">{help}</span>}
  </div>
);

const cropLabel = (c: { nombre: string; eppo: string | null }) => (c.eppo ? `${c.nombre} (${c.eppo})` : c.nombre);

/** The crop: searched in the MAPA catalogue by name or EPPO code; a name typed by hand when it is not there. */
export const CropPicker: React.FC<{
  crops: MapaCrop[]; form: DirectForm; set: (patch: Partial<DirectForm>) => void; inputId: string;
}> = ({ crops, form, set, inputId }) => {
  const { t } = useTranslation('cue');
  const [query, setQuery] = useState('');
  if (form.cultivo_mapa) {
    const chosen = crops.find((c) => c.codigo === form.cultivo_mapa && (c.eppo || '') === form.cultivo_eppo);
    return (
      <div className="flex items-center gap-2">
        <span className="text-sm font-medium text-nkz-text-primary">{chosen ? cropLabel(chosen) : form.cultivo_mapa}</span>
        <button type="button" className={BUTTON} onClick={() => set({ cultivo_mapa: '', cultivo_eppo: '' })}>
          {t('registro.direct.cropChange')}
        </button>
      </div>
    );
  }
  const matches = cropMatches(crops, query);
  return (
    <div className="flex flex-col gap-1">
      <input id={inputId} type="search" value={query} onChange={(e) => setQuery(e.target.value)} className={INPUT}
        placeholder={t('registro.direct.cropSearch')} autoComplete="off" />
      {matches.length > 0 && (
        <select size={Math.min(matches.length, 8)} aria-label={t('registro.direct.cropResults')} className={INPUT} value=""
          onChange={(e) => {
            const [codigo, eppo] = e.target.value.split('|');
            set({ cultivo_mapa: codigo, cultivo_eppo: eppo || '', cultivo_nombre: '' });
          }}>
          {matches.map((c) => (
            <option key={`${c.codigo}|${c.eppo || ''}`} value={`${c.codigo}|${c.eppo || ''}`}>{cropLabel(c)}</option>
          ))}
        </select>
      )}
      {query.trim().length >= 2 && matches.length === 0 && (
        <span className="text-xs text-nkz-text-secondary">{t('registro.direct.cropNone')}</span>
      )}
      <input aria-label={t('registro.direct.field.cultivo_nombre')} type="text" maxLength={200} value={form.cultivo_nombre}
        onChange={(e) => set({ cultivo_nombre: e.target.value })} className={INPUT} placeholder={t('registro.direct.cropFreeText')} />
    </div>
  );
};

/** The applicators and equipment of the masters, each read on its own: one failing says nothing of the other. */
function useMasters(active: boolean, withInactive: boolean): Masters {
  const [masters, setMasters] = useState<Masters>(LOADING_MASTERS);
  useEffect(() => {
    if (!active) return undefined;
    let current = true;
    setMasters(LOADING_MASTERS);
    const failed: MasterList<never> = { state: 'error', items: [] };
    maestrosApi.listAplicadores(undefined, withInactive).then(applicatorsOf)
      .then((items): MasterList<Applicator> => ({ state: 'ready', items }), () => failed)
      .then((applicators) => { if (current) setMasters((m) => ({ ...m, applicators })); });
    maestrosApi.listEquipos().then(equipmentOf)
      .then((items): Masters['equipment'] => ({ state: 'ready', items }), () => failed)
      .then((equipment) => { if (current) setMasters((m) => ({ ...m, equipment })); });
    return () => { current = false; };
  }, [active, withInactive]);
  return masters;
}

/** The pests the MAPA authorises the product for, to suggest them; none when the product is not found. */
function useAuthorisedPests(number: string): string[] {
  const [pests, setPests] = useState<string[]>([]);
  useEffect(() => {
    setPests([]);
    const wanted = number.trim();
    if (wanted.length < 3) return undefined;
    let current = true;
    const timer = setTimeout(() => {
      catalogosApi.productoRopo(wanted)
        .then((p: { plagas_autorizadas?: unknown }) => { if (current && Array.isArray(p?.plagas_autorizadas)) setPests(p.plagas_autorizadas.map(String)); })
        .catch(() => undefined);  // only suggestions: the pest can always be typed
    }, 400);
    return () => { current = false; clearTimeout(timer); };
  }, [number]);
  return pests;
}

/** Product and registry number, chosen from the MAPA catalogue or typed. The form compels both, as always. */
const ProductField: React.FC<{ id: string; form: DirectForm; set: (patch: Partial<DirectForm>) => void }> = ({ id, form, set }) => {
  const { t } = useTranslation('cue');
  const catalogue = useCatalogue(productStore);
  const [used, setUsed] = useState<UsedProduct[]>([]);
  useEffect(() => {
    let current = true;
    loadUsedProducts()
      .then((products) => { if (current) setUsed(products); })
      // Only an order of preference: the same products are in the catalogue.
      .catch((err) => console.warn('[cue] used products not read', err));
    return () => { current = false; };
  }, []);
  const value = useMemo(() => ({ name: form.producto, number: form.numero_registro }), [form.producto, form.numero_registro]);
  return (
    <ProductPicker id={id} label={t('registro.direct.field.producto')} value={value} catalogue={catalogue} used={used} t={t}
      onRetry={() => void productStore.refresh()} maxLength={200}
      onChange={({ name, number }) => set({ producto: name, numero_registro: number })} />
  );
};

type Details = Pick<DirectForm, 'aplicador_id' | 'plaga' | 'equipo' | 'equipo_descripcion' | 'eficacia'>;

/** Applicator, pest, equipment and efficacy: the same fields to make a record and to complete one. */
export const DetailFields: React.FC<{
  values: Details; set: (patch: Partial<Details>) => void; masters: Masters; pests: string[]; idPrefix: string;
  show: { aplicador: boolean; plaga: boolean; equipo: boolean; eficacia: boolean }; onOpenMasters?: () => void;
}> = ({ values, set, masters, pests, idPrefix, show, onOpenMasters }) => {
  const { t } = useTranslation('cue');
  const id = (name: string) => `${idPrefix}-${name}`;
  const { applicators, equipment } = masters;
  return (
    <>
      {show.aplicador && (
        <Field id={id('aplicador')} label={t('registro.direct.field.aplicador')}>
          <select id={id('aplicador')} value={values.aplicador_id} disabled={applicators.state !== 'ready'}
            onChange={(e) => set({ aplicador_id: e.target.value })} className={INPUT}>
            <option value="">{t('registro.direct.choose')}</option>
            {applicators.items.map((a) => (
              <option key={a.id} value={a.id}>{a.activo ? a.nombre : `${a.nombre} (${t('registro.direct.inactive')})`}</option>
            ))}
          </select>
          {applicators.state === 'error' && <span className="text-xs text-nkz-warning-strong">{t('registro.direct.applicatorsUnreadable')}</span>}
          {applicators.state === 'ready' && applicators.items.length === 0 && (
            <span className="text-xs text-nkz-danger-strong">{t('registro.direct.noApplicators')}</span>
          )}
          {applicators.state === 'ready' && applicators.items.length === 0 && onOpenMasters && (
            <button type="button" onClick={onOpenMasters} className={BUTTON}>{t('registro.direct.openMasters')}</button>
          )}
        </Field>
      )}
      {show.plaga && (
        <Field id={id('plaga')} label={t('registro.direct.field.plaga')}>
          <input id={id('plaga')} type="text" maxLength={200} value={values.plaga} autoComplete="off"
            list={pests.length > 0 ? id('plagas') : undefined} onChange={(e) => set({ plaga: e.target.value })} className={INPUT} />
          {pests.length > 0 && <datalist id={id('plagas')}>{pests.map((p) => <option key={p} value={p} />)}</datalist>}
        </Field>
      )}
      {show.equipo && (
        <Field id={id('equipo')} label={t('registro.direct.field.equipo')}>
          <select id={id('equipo')} value={values.equipo} onChange={(e) => set({ equipo: e.target.value, equipo_descripcion: '' })} className={INPUT}>
            <option value="">{t('registro.direct.choose')}</option>
            {equipment.items.map((e) => <option key={e.numero} value={e.numero}>{[e.numero, e.nombre].filter(Boolean).join(' · ')}</option>)}
            <option value={EQUIPMENT_OTHER}>{t('registro.direct.equipmentOther')}</option>
          </select>
          {values.equipo === EQUIPMENT_OTHER && (
            <input type="text" maxLength={200} value={values.equipo_descripcion} aria-label={t('registro.direct.equipmentDescription')}
              placeholder={t('registro.direct.equipmentDescription')} onChange={(e) => set({ equipo_descripcion: e.target.value })} className={INPUT} />
          )}
          {!(values.equipo === EQUIPMENT_OTHER ? values.equipo_descripcion.trim() : values.equipo) && (
            <span className="text-xs text-nkz-warning-strong">{t('registro.direct.equipmentMissing')}</span>
          )}
          {equipment.state === 'error' && <span className="text-xs text-nkz-warning-strong">{t('registro.direct.equipmentUnreadable')}</span>}
        </Field>
      )}
      {show.eficacia && (
        <Field id={id('eficacia')} label={t('registro.direct.field.eficacia')}>
          <select id={id('eficacia')} value={values.eficacia} onChange={(e) => set({ eficacia: e.target.value })} className={INPUT}>
            <option value="">{t('registro.direct.efficacyLater')}</option>
            {EFFICACY_VALUES.map((x) => <option key={x} value={x}>{t(efficacyKey(x))}</option>)}
          </select>
        </Field>
      )}
    </>
  );
};

/** Fills what a record made in cue lacks, and states its efficacy once it is known. */
export const CompleteDirectForm: React.FC<{ row: RegistroRow; onSaved: () => void }> = ({ row, onSaved }) => {
  const { t } = useTranslation('cue');
  const [open, setOpen] = useState(false);
  const [values, setValues] = useState<Details>({ aplicador_id: '', plaga: '', equipo: '', equipo_descripcion: '', eficacia: '' });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const masters = useMasters(open, true);
  const pests = useAuthorisedPests(open ? row.numero_registro || '' : '');
  const gaps = directGaps(row);
  if (!gaps) return null;

  const save = async () => {
    const body = detailsBody(values);
    if (Object.keys(body).length === 0) {
      setError(t('registro.direct.nothingToComplete'));
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await directApi.complete(entityIdOf(row.registro_id), { ...body, version: row.version });
      onSaved();
    } catch (err) {
      setError(t(directErrorKey(err)));
    } finally {
      setSaving(false);
    }
  };

  const lacks = gaps.aplicador || gaps.plaga || gaps.equipo;
  if (!open) {
    return (
      <button type="button" onClick={() => setOpen(true)} className={`${BUTTON} mt-2`}>
        {t(lacks ? 'registro.direct.complete' : 'registro.direct.stateEfficacy')}
      </button>
    );
  }
  return (
    <div className="mt-2 space-y-2">
      <div className="grid grid-cols-2 gap-3">
        <DetailFields values={values} set={(patch) => setValues((v) => ({ ...v, ...patch }))} masters={masters} pests={pests}
          idPrefix={`complete-${entityIdOf(row.registro_id)}`} show={{ ...gaps, eficacia: true }} />
      </div>
      {error && <div className="text-xs text-nkz-danger-strong">{error}</div>}
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={save} disabled={saving} className={BUTTON}>{t('registro.direct.saveCompletion')}</button>
        <button type="button" onClick={() => setOpen(false)} disabled={saving} className={BUTTON}>{t('registro.move.cancel')}</button>
      </div>
    </div>
  );
};

/** Records a treatment of seed or of a closed space (Reg. (UE) 2023/564 annex rows 3 and 2). Nothing is sent until
 * every field the backend asks for is filled; the key made when the form opens makes a retry safe. */
export const DirectRecordForm: React.FC<{
  options: DirectOptions; form: DirectForm; setForm: (form: DirectForm) => void; masters: Masters; onOpenMasters: () => void;
  onSaved: () => void; onClose: () => void;
}> = ({ options, form, setForm, masters, onOpenMasters, onSaved, onClose }) => {
  const { t } = useTranslation('cue');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [missing, setMissing] = useState<string[]>([]);

  // Two changes in one event must add up: each starts from the latest form, not from the one last drawn.
  const latest = useRef(form);
  latest.current = form;
  const set = (patch: Partial<DirectForm>) => { latest.current = { ...latest.current, ...patch }; setForm(latest.current); };
  const pests = useAuthorisedPests(offers(options, 'plaga') ? form.numero_registro : '');
  const switchKind = (kind: DirectKind) => { setForm(emptyDirectForm(kind, newKey())); setMissing([]); setError(null); };
  const doseUnits = form.kind === 'semilla' ? SEED_DOSE_UNITS
    : form.medida === 'volumen' ? SPACE_VOLUME_UNITS : SPACE_SURFACE_UNITS;

  const save = async () => {
    const errors = directFormErrors(form, { applicators: masters.applicators.state, pest: offers(options, 'plaga') });
    setMissing(errors);
    if (errors.length > 0) return;
    setSaving(true);
    setError(null);
    try {
      await directApi.create(directBody(form));
      onSaved();
    } catch (err) {
      setError(t(directErrorKey(err)));
    } finally {
      setSaving(false);
    }
  };

  const id = (name: string) => `direct-${name}`;
  return (
    <div className="bg-nkz-surface border border-nkz-border rounded-lg p-3 space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        {(['semilla', 'espacio'] as DirectKind[]).map((kind) => (
          <button key={kind} type="button" onClick={() => switchKind(kind)} disabled={saving}
            className={`${BUTTON} ${form.kind === kind ? 'bg-nkz-surface-sunken font-semibold' : ''}`}>
            {t(`registro.direct.kind.${kind}`)}
          </button>
        ))}
      </div>
      <div className="text-xs text-nkz-text-secondary">{t(`registro.direct.hint.${form.kind}`)}</div>

      <div className="grid grid-cols-2 gap-3">
        <Field id={id('dia')} label={t('registro.direct.field.dia')}>
          <input id={id('dia')} type="date" value={form.dia} onChange={(e) => set({ dia: e.target.value })} className={INPUT} />
        </Field>
        {form.kind === 'semilla' ? (
          <Field id={id('explotacion')} label={t('registro.direct.field.explotacion')}>
            <select id={id('explotacion')} value={form.explotacion_id} onChange={(e) => set({ explotacion_id: e.target.value })} className={INPUT}>
              <option value="">{t('registro.direct.choose')}</option>
              {options.explotaciones.map((f) => <option key={f.id} value={f.id}>{f.nombre || f.id}</option>)}
            </select>
          </Field>
        ) : (
          <Field id={id('instalacion')} label={t('registro.direct.field.instalacion')}>
            <select id={id('instalacion')} value={form.instalacion_id} onChange={(e) => set({ instalacion_id: e.target.value })} className={INPUT}>
              <option value="">{t('registro.direct.choose')}</option>
              {options.instalaciones.map((f) => (
                <option key={f.id} value={f.id}>{`${f.nombre || f.id} · ${t(`registro.direct.facility.${f.tipo}`)}`}</option>
              ))}
            </select>
            {options.instalaciones.length === 0 && (
              <span className="text-xs text-nkz-text-secondary">{t('registro.direct.noFacilities')}</span>
            )}
          </Field>
        )}
        <ProductField id={id('producto')} form={form} set={set} />
        {form.kind === 'espacio' && (
          <Field id={id('medida')} label={t('registro.direct.field.medida')}>
            <select id={id('medida')} value={form.medida} className={INPUT}
              onChange={(e) => {
                const medida = e.target.value as DirectForm['medida'];
                set({ medida, unidad_dosis: (medida === 'volumen' ? SPACE_VOLUME_UNITS : SPACE_SURFACE_UNITS)[0] });
              }}>
              <option value="volumen">{t('registro.direct.measure.volumen')}</option>
              <option value="superficie">{t('registro.direct.measure.superficie')}</option>
            </select>
          </Field>
        )}
        {form.kind === 'espacio' && (
          <Field id={id('dimension')} label={t(`registro.direct.field.${form.medida}`)}>
            <input id={id('dimension')} type="text" inputMode="decimal" value={form.dimension} onChange={(e) => set({ dimension: e.target.value })} className={INPUT} />
          </Field>
        )}
        <Field id={id('dosis')} label={t('registro.direct.field.dosis')}>
          <div className="flex gap-2">
            <input id={id('dosis')} type="text" inputMode="decimal" value={form.dosis} onChange={(e) => set({ dosis: e.target.value })} className={`${INPUT} flex-1`} />
            <select aria-label={t('registro.direct.field.unidad_dosis')} value={form.unidad_dosis} onChange={(e) => set({ unidad_dosis: e.target.value })} className={INPUT}>
              {doseUnits.map((u) => <option key={u} value={u}>{u}</option>)}
            </select>
          </div>
        </Field>
        {form.kind === 'semilla' && (
          <Field id={id('cantidad')} label={t('registro.direct.field.cantidad_tratada')}>
            <div className="flex gap-2">
              <input id={id('cantidad')} type="text" inputMode="decimal" value={form.cantidad_tratada} onChange={(e) => set({ cantidad_tratada: e.target.value })} className={`${INPUT} flex-1`} />
              <select aria-label={t('registro.direct.field.unidad_cantidad')} value={form.unidad_cantidad} onChange={(e) => set({ unidad_cantidad: e.target.value })} className={INPUT}>
                {SEED_QUANTITY_UNITS.map((u) => <option key={u} value={u}>{t(`registro.direct.quantityUnit.${u}`)}</option>)}
              </select>
            </div>
          </Field>
        )}
        {form.kind === 'semilla' && (
          <Field id={id('lote')} label={t('registro.direct.field.lote')}>
            <input id={id('lote')} type="text" maxLength={200} value={form.lote} onChange={(e) => set({ lote: e.target.value })} className={INPUT} />
          </Field>
        )}
        <Field id={id('cultivo')} label={t('registro.direct.field.cultivo')}>
          <CropPicker crops={options.cultivos} form={form} set={set} inputId={id('cultivo')} />
        </Field>
        {form.kind === 'espacio' && (
          <Field id={id('situacion')} label={t('registro.direct.field.situacion_tierra')} help={t('registro.direct.help.situacion_tierra')}>
            <input id={id('situacion')} type="text" maxLength={200} value={form.situacion_tierra} onChange={(e) => set({ situacion_tierra: e.target.value })} className={INPUT}
              placeholder={t('registro.direct.example.situacion_tierra')} aria-describedby={helpId(id('situacion'))} />
          </Field>
        )}
        {form.kind === 'espacio' && (
          <Field id={id('bbch')} label={t('registro.direct.field.bbch')} help={t('registro.direct.help.bbch')}>
            <input id={id('bbch')} type="text" maxLength={10} value={form.bbch} onChange={(e) => set({ bbch: e.target.value })} className={INPUT}
              placeholder={t('registro.direct.example.bbch')} aria-describedby={helpId(id('bbch'))} />
          </Field>
        )}
        <DetailFields values={form} set={set} masters={masters} pests={pests} idPrefix="direct" onOpenMasters={onOpenMasters}
          show={{ aplicador: true, plaga: offers(options, 'plaga'), equipo: offers(options, 'equipo_roma'), eficacia: offers(options, 'eficacia') }} />
        <Field id={id('observaciones')} label={t('registro.direct.field.observaciones')}>
          <input id={id('observaciones')} type="text" maxLength={200} value={form.observaciones} onChange={(e) => set({ observaciones: e.target.value })} className={INPUT} />
        </Field>
      </div>

      {missing.length > 0 && (
        <div className="text-xs text-nkz-danger-strong">
          {t('registro.direct.missing')}: {missing.map((m) => t(`registro.direct.field.${m}`)).join(', ')}
        </div>
      )}
      {error && (
        <div className="bg-nkz-danger-soft border border-nkz-danger/30 rounded p-3 flex items-center gap-2 text-sm text-nkz-danger-strong">
          <AlertCircle className="h-4 w-4 text-nkz-danger flex-shrink-0" />
          <span>{error}</span>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={save} disabled={saving || masters.applicators.state === 'loading'} className={BUTTON}>
          {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
          {t('registro.direct.save')}
        </button>
        <button type="button" onClick={onClose} disabled={saving} className={BUTTON}>{t('registro.move.cancel')}</button>
      </div>
    </div>
  );
};

/** One record made in cue, as the register fixed it. */
export const DirectRecordCard: React.FC<{ row: RegistroRow; footer?: React.ReactNode }> = ({ row, footer }) => {
  const { t } = useTranslation('cue');
  const seed = row.tipo_registro === DIRECT_SEED;
  const withdrawn = row.estado_registro === 'anulado';
  const missing = shownMissing(row);
  const crop = row.cultivo_nombre ? `${row.cultivo_nombre}${row.cultivo_eppo ? ` (${row.cultivo_eppo})` : ''}` : (row.situacion_tierra || '—');
  const dimension = row.volumen_m3 != null ? `${row.volumen_m3} m³` : row.superficie_m2 != null ? `${row.superficie_m2} m²` : '—';
  return (
    <div className={`border rounded-lg p-3 ${withdrawn ? 'bg-nkz-surface-sunken border-nkz-border' : 'bg-nkz-surface border-nkz-border'}`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="font-semibold text-nkz-text-primary text-sm">{row.producto || t('registro.noProduct')}</div>
          <div className="text-xs text-nkz-text-muted">
            {[t(seed ? 'registro.direct.kind.semilla' : 'registro.direct.kind.espacio'), row.numero_registro, row.fecha].filter(Boolean).join(' · ')}
          </div>
        </div>
        {withdrawn && (
          <span className="text-xs font-medium px-2 py-0.5 rounded bg-nkz-surface-sunken text-nkz-text-secondary">{t('registro.withdrawn')}</span>
        )}
      </div>
      <div className="text-xs text-nkz-text-secondary mt-2 grid grid-cols-2 gap-1">
        {seed ? (
          <>
            <div>{t('registro.direct.field.explotacion')}: {row.explotacion_nombre || '—'}</div>
            {row.explotacion_direccion && <div>{t('registro.direct.address')}: {row.explotacion_direccion}</div>}
            <div>{t('registro.direct.field.lote')}: {row.semilla_lote || '—'}</div>
            <div>{t('registro.direct.field.cantidad_tratada')}: {row.cantidad_tratada != null ? `${row.cantidad_tratada} ${t(`registro.direct.quantityUnit.${row.cantidad_tratada_unidad}`)}` : '—'}</div>
          </>
        ) : (
          <>
            <div>{t('registro.direct.field.instalacion')}: {row.instalacion_nombre || '—'}{row.instalacion_tipo ? ` · ${t(`registro.direct.facility.${row.instalacion_tipo}`)}` : ''}</div>
            {row.instalacion_direccion && <div>{t('registro.direct.address')}: {row.instalacion_direccion}</div>}
            <div>{t('registro.direct.field.dimension')}: {dimension}</div>
            {row.bbch && <div>{t('registro.bbch')}: {row.bbch}</div>}
          </>
        )}
        <div>{t('registro.cropOrSituation')}: {crop}</div>
        <div>{t('registro.dose')}: {row.dosis != null ? `${row.dosis} ${row.unidad_dosis || ''}` : '—'}</div>
        {row.cantidad_total != null && <div>{t('registro.total')}: {row.cantidad_total} {row.cantidad_total_unidad}</div>}
        {row.aplicador_nombre && <div>{t('registro.direct.field.aplicador')}: {row.aplicador_nombre}</div>}
        {row.plaga && <div>{t('registro.direct.field.plaga')}: {row.plaga}</div>}
        {(row.equipo_roma || row.equipo_descripcion) && <div>{t('registro.direct.field.equipo')}: {row.equipo_roma || row.equipo_descripcion}</div>}
        {row.eficacia && <div>{t('registro.direct.field.eficacia')}: {efficacyKey(row.eficacia) ? t(efficacyKey(row.eficacia)) : row.eficacia}</div>}
      </div>
      {missing.length > 0 && !withdrawn && (
        <div className="mt-1 text-xs text-nkz-danger-strong">
          {t('registro.missingLabel')}: {missing.map((m) => t(directMissingKey(m))).join(', ')}
        </div>
      )}
      <div className="mt-1 text-xs text-nkz-text-secondary">{t('registro.direct.notSent')}</div>
      {withdrawn && row.baja_motivo && (
        <div className="mt-1 text-xs text-nkz-text-secondary">
          {t('registro.move.withdrawnBecause')}: {row.baja_motivo}{row.baja_fecha ? ` (${row.baja_fecha.slice(0, 10)})` : ''}
        </div>
      )}
      {footer}
    </div>
  );
};

/** The records made in cue, and (for an adviser or an administrator) the form to make one. */
export const DirectRecordsBlock: React.FC<{
  rows: RegistroRow[]; canManage: boolean; draft: DirectDraft; onChanged: () => void; renderFooter: (row: RegistroRow) => React.ReactNode;
}> = ({ rows, canManage, draft, onChanged, renderFooter }) => {
  const { t } = useTranslation('cue');
  const { form, setForm, openMasters } = draft;
  const open = canManage && form !== null;
  const masters = useMasters(open, false);
  const [options, setOptions] = useState<DirectOptions | null>(null);
  const [error, setError] = useState<string | null>(null);
  const direct = rows.filter(isDirect);

  useEffect(() => {
    if (!open || options) return;
    directApi.options()
      .then((body: DirectOptions) => setOptions(body))
      .catch((err: unknown) => setError(t(directErrorKey(err))));
  }, [open, options, t]);

  if (!canManage && direct.length === 0) return null;
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-3 bg-nkz-surface border border-nkz-border rounded-lg p-3">
        <div>
          <div className="text-sm font-semibold text-nkz-text-primary">{t('registro.direct.title')}</div>
          <div className="text-xs text-nkz-text-secondary">{t('registro.direct.lead')}</div>
        </div>
        {canManage && !open && (
          <button type="button" onClick={() => setForm(emptyDirectForm('semilla', newKey()))} className={PRIMARY}>
            <Plus className="h-4 w-4" />
            {t('registro.direct.add')}
          </button>
        )}
      </div>
      {open && error && <div className="text-xs text-nkz-danger-strong">{error}</div>}
      {open && !error && !options && <Loader2 className="h-4 w-4 animate-spin text-nkz-accent-base" />}
      {open && form && options && (
        <DirectRecordForm options={options} form={form} setForm={setForm} masters={masters} onOpenMasters={openMasters}
          onClose={() => setForm(null)} onSaved={() => { setForm(null); setOptions(null); onChanged(); }} />
      )}
      {direct.map((row) => <DirectRecordCard key={row.registro_id} row={row} footer={renderFooter(row)} />)}
    </div>
  );
};
