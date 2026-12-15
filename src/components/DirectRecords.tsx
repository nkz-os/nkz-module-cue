import React, { useEffect, useState } from 'react';
import { useTranslation } from '@nekazari/sdk';
import { AlertCircle, Loader2, Plus } from 'lucide-react';
import { directApi } from '../services/cueApi';
import {
  DirectForm, DirectKind, RegistroRow, SEED_DOSE_UNITS, SEED_QUANTITY_UNITS, SPACE_SURFACE_UNITS, SPACE_VOLUME_UNITS,
  directBody, directErrorKey, directFormErrors, emptyDirectForm, isDirect, missingKey, shownMissing, DIRECT_SEED,
  MapaCrop, cropMatches,
} from '../lib/registro';

const BUTTON = 'px-2.5 py-1.5 text-xs border border-nkz-border-strong rounded hover:bg-nkz-surface-sunken flex items-center gap-1 disabled:opacity-50';
const INPUT = 'border border-nkz-border-strong rounded px-2.5 py-1.5 text-sm bg-white';

interface Place { id: string; tipo?: string; nombre: string | null; categoria?: string[] }
const PRIMARY = 'px-3 py-1.5 text-sm font-medium bg-nkz-accent-base text-white rounded hover:bg-nkz-accent-strong flex items-center gap-1.5 disabled:opacity-50';

export interface DirectOptions { instalaciones: Place[]; explotaciones: Place[]; cultivos: MapaCrop[] }

function newKey(): string {
  return crypto.randomUUID();
}

const Field: React.FC<{ id: string; label: string; children: React.ReactNode }> = ({ id, label, children }) => (
  <div className="flex flex-col gap-1">
    <label className="text-xs font-medium text-gray-700" htmlFor={id}>{label}</label>
    {children}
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
        <span className="text-sm font-medium text-gray-900">{chosen ? cropLabel(chosen) : form.cultivo_mapa}</span>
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
        <span className="text-xs text-gray-600">{t('registro.direct.cropNone')}</span>
      )}
      <input aria-label={t('registro.direct.field.cultivo_nombre')} type="text" maxLength={200} value={form.cultivo_nombre}
        onChange={(e) => set({ cultivo_nombre: e.target.value })} className={INPUT} placeholder={t('registro.direct.cropFreeText')} />
    </div>
  );
};

/** Records a treatment of seed or of a closed space (Reg. (UE) 2023/564 annex rows 3 and 2). Nothing is sent until
 * every field the backend asks for is filled; the key made when the form opens makes a retry safe. */
export const DirectRecordForm: React.FC<{ options: DirectOptions; onSaved: () => void; onClose: () => void }> = (
  { options, onSaved, onClose },
) => {
  const { t } = useTranslation('cue');
  const [form, setForm] = useState<DirectForm>(() => emptyDirectForm('semilla', newKey()));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [missing, setMissing] = useState<string[]>([]);

  const set = (patch: Partial<DirectForm>) => setForm((f) => ({ ...f, ...patch }));
  const switchKind = (kind: DirectKind) => { setForm(emptyDirectForm(kind, newKey())); setMissing([]); setError(null); };
  const doseUnits = form.kind === 'semilla' ? SEED_DOSE_UNITS
    : form.medida === 'volumen' ? SPACE_VOLUME_UNITS : SPACE_SURFACE_UNITS;

  const save = async () => {
    const errors = directFormErrors(form);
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
    <div className="bg-white border border-nkz-border rounded-lg p-3 space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        {(['semilla', 'espacio'] as DirectKind[]).map((kind) => (
          <button key={kind} type="button" onClick={() => switchKind(kind)} disabled={saving}
            className={`${BUTTON} ${form.kind === kind ? 'bg-nkz-surface-sunken font-semibold' : ''}`}>
            {t(`registro.direct.kind.${kind}`)}
          </button>
        ))}
      </div>
      <div className="text-xs text-gray-600">{t(`registro.direct.hint.${form.kind}`)}</div>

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
              <span className="text-xs text-gray-600">{t('registro.direct.noFacilities')}</span>
            )}
          </Field>
        )}
        <Field id={id('producto')} label={t('registro.direct.field.producto')}>
          <input id={id('producto')} type="text" maxLength={200} value={form.producto} onChange={(e) => set({ producto: e.target.value })} className={INPUT} />
        </Field>
        <Field id={id('numero')} label={t('registro.direct.field.numero_registro')}>
          <input id={id('numero')} type="text" maxLength={200} value={form.numero_registro} onChange={(e) => set({ numero_registro: e.target.value })} className={INPUT} />
        </Field>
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
          <Field id={id('situacion')} label={t('registro.direct.field.situacion_tierra')}>
            <input id={id('situacion')} type="text" maxLength={200} value={form.situacion_tierra} onChange={(e) => set({ situacion_tierra: e.target.value })} className={INPUT} />
          </Field>
        )}
        {form.kind === 'espacio' && (
          <Field id={id('bbch')} label={t('registro.direct.field.bbch')}>
            <input id={id('bbch')} type="text" maxLength={10} value={form.bbch} onChange={(e) => set({ bbch: e.target.value })} className={INPUT} />
          </Field>
        )}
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
        <div className="bg-red-50 border border-red-200 rounded p-3 flex items-center gap-2 text-sm text-nkz-danger-strong">
          <AlertCircle className="h-4 w-4 text-nkz-danger flex-shrink-0" />
          <span>{error}</span>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={save} disabled={saving} className={BUTTON}>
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
    <div className={`border rounded-lg p-3 ${withdrawn ? 'bg-nkz-surface-sunken border-nkz-border' : 'bg-white border-nkz-border'}`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="font-semibold text-gray-900 text-sm">{row.producto || t('registro.noProduct')}</div>
          <div className="text-xs text-gray-500">
            {[t(seed ? 'registro.direct.kind.semilla' : 'registro.direct.kind.espacio'), row.numero_registro, row.fecha].filter(Boolean).join(' · ')}
          </div>
        </div>
        {withdrawn && (
          <span className="text-xs font-medium px-2 py-0.5 rounded bg-gray-200 text-gray-700">{t('registro.withdrawn')}</span>
        )}
      </div>
      <div className="text-xs text-gray-700 mt-2 grid grid-cols-2 gap-1">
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
      </div>
      {missing.length > 0 && !withdrawn && (
        <div className="mt-1 text-xs text-nkz-danger-strong">
          {t('registro.missingLabel')}: {missing.map((m) => t(missingKey(m))).join(', ')}
        </div>
      )}
      <div className="mt-1 text-xs text-gray-600">{t('registro.direct.notSent')}</div>
      {withdrawn && row.baja_motivo && (
        <div className="mt-1 text-xs text-gray-700">
          {t('registro.move.withdrawnBecause')}: {row.baja_motivo}{row.baja_fecha ? ` (${row.baja_fecha.slice(0, 10)})` : ''}
        </div>
      )}
      {footer}
    </div>
  );
};

/** The records made in cue, and (for an adviser or an administrator) the form to make one. */
export const DirectRecordsBlock: React.FC<{
  rows: RegistroRow[]; canManage: boolean; onChanged: () => void; renderFooter: (row: RegistroRow) => React.ReactNode;
}> = ({ rows, canManage, onChanged, renderFooter }) => {
  const { t } = useTranslation('cue');
  const [open, setOpen] = useState(false);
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
      <div className="flex flex-wrap items-center justify-between gap-3 bg-white border border-nkz-border rounded-lg p-3">
        <div>
          <div className="text-sm font-semibold text-gray-900">{t('registro.direct.title')}</div>
          <div className="text-xs text-gray-600">{t('registro.direct.lead')}</div>
        </div>
        {canManage && !open && (
          <button type="button" onClick={() => setOpen(true)} className={PRIMARY}>
            <Plus className="h-4 w-4" />
            {t('registro.direct.add')}
          </button>
        )}
      </div>
      {open && error && <div className="text-xs text-nkz-danger-strong">{error}</div>}
      {open && !error && !options && <Loader2 className="h-4 w-4 animate-spin text-nkz-accent-base" />}
      {open && options && (
        <DirectRecordForm options={options} onClose={() => setOpen(false)}
          onSaved={() => { setOpen(false); setOptions(null); onChanged(); }} />
      )}
      {direct.map((row) => <DirectRecordCard key={row.registro_id} row={row} footer={renderFooter(row)} />)}
    </div>
  );
};
