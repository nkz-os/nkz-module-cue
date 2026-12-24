import React, { useCallback, useEffect, useState } from 'react';
import { useAuth, useTranslation } from '@nekazari/sdk';
import { AlertCircle, AlertTriangle, CheckCircle, Download, FileSpreadsheet, Loader2, RefreshCw, ShieldCheck } from 'lucide-react';
import { getGestorTargetTenant, maestrosApi, registroApi } from '../services/cueApi';
import { CompleteDirectForm, DirectDraft, DirectRecordsBlock } from './DirectRecords';
import {
  LAND_SITUATION_MAX, Pending, PendingTreatment, REASON_MAX, RECORD_MANAGER_ROLES, RecordVersion, RegistroRow, canChooseEnclosures, causeKey, completionErrorKey, confirmedEnclosures,
  cropOrSituation, efficacyKey, enclosuresOf, entityIdOf, exceedsEnclosures, fixedReasonKey, isSendable,
  landSituationError, missingKey, shownMissing, needsLandSituation, noticeKeys, pendingOf, reasonError, registerErrorKey, ruleKey, statesTheRest,
  rowsOf, validationKey, versionChangeKey, versionText, warnBeforeExport, isSeedUse, seedUsesBySowing, seedNoticeKeys, isDirect,
} from '../lib/registro';

const BADGE: Record<string, string> = {
  valido: 'bg-nkz-success-soft text-nkz-success-strong',
  no_valido: 'bg-nkz-danger-soft text-nkz-danger-strong',
  no_validado: 'bg-nkz-warning-soft text-nkz-warning-strong',
  none: 'bg-nkz-bg-muted text-nkz-text-secondary',
};

const BUTTON = 'px-2.5 py-1.5 text-xs bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded hover:bg-nkz-surface-sunken flex items-center gap-1 disabled:opacity-50';

/** An adviser or administrator of this tenant; a gestor acting for another one is not (the backend refuses). */
function useCanManageRecords(): boolean {
  const { hasAnyRole } = useAuth();
  return !getGestorTargetTenant() && hasAnyRole(RECORD_MANAGER_ROLES);
}

/** Withdraws a record, or restores a withdrawn one. Nothing is sent until the reason is written and confirmed. */
export const MoveRecordForm: React.FC<{ row: RegistroRow; onSaved: () => void }> = ({ row, onSaved }) => {
  const { t } = useTranslation('cue');
  const move = row.estado_registro === 'anulado' ? 'restore' : 'withdraw';
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async () => {
    const invalid = reasonError(reason);
    if (invalid) {
      setError(t(`registro.move.${invalid}`, { max: REASON_MAX }));
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await registroApi[move](entityIdOf(row.registro_id), reason);
      onSaved();
    } catch (err) {
      setError(t(completionErrorKey(err)));
    } finally {
      setSaving(false);
    }
  };

  if (!open) {
    return (
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <button type="button" onClick={() => setOpen(true)} className={BUTTON}>{t(`registro.move.${move}`)}</button>
      </div>
    );
  }
  return (
    <div className="mt-2 space-y-2">
      <div className="text-xs text-nkz-text-secondary">{t(`registro.move.${move}Hint`)}</div>
      <div className="flex flex-wrap items-center gap-2">
        <label className="text-xs font-medium text-nkz-text-secondary" htmlFor={`motivo-${row.registro_id}`}>
          {t('registro.move.reason')}
        </label>
        <input
          id={`motivo-${row.registro_id}`}
          type="text"
          value={reason}
          maxLength={REASON_MAX}
          onChange={(e) => setReason(e.target.value)}
          className="border border-nkz-border-strong rounded px-2.5 py-1.5 text-sm bg-nkz-surface flex-1"
        />
        <button type="button" onClick={save} disabled={saving} className={BUTTON}>
          {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
          {t(`registro.move.${move}Confirm`)}
        </button>
        <button type="button" onClick={() => { setOpen(false); setError(null); }} disabled={saving} className={BUTTON}>
          {t('registro.move.cancel')}
        </button>
        {error && <span className="text-xs text-nkz-danger-strong">{error}</span>}
      </div>
    </div>
  );
};

interface Adviser {
  id: number;
  nombre: string;
}

/** Names the adviser of a treatment, from the advisers of the masters (only some farms need one). */
export const AdviserForm: React.FC<{ row: RegistroRow; onSaved: () => void }> = ({ row, onSaved }) => {
  const { t } = useTranslation('cue');
  const [advisers, setAdvisers] = useState<Adviser[] | null>(null);
  const [chosen, setChosen] = useState('');
  const [day, setDay] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const open = async () => {
    setBusy(true);
    setError(null);
    try {
      setAdvisers(await maestrosApi.listAplicadores('asesor_gip'));
    } catch {
      setError(t('registro.adviser.loadError'));
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (!chosen || !day) {
      setError(t('registro.adviser.incomplete'));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await registroApi.completeAdviser(entityIdOf(row.registro_id), Number(chosen), day);
      onSaved();
    } catch (err) {
      setError(t(completionErrorKey(err)));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-nkz-text-secondary">
      {!advisers && (
        <button type="button" onClick={open} disabled={busy} className={BUTTON}>
          {t(row.asesor_nombre ? 'registro.adviser.change' : 'registro.adviser.add')}
        </button>
      )}
      {advisers && advisers.length === 0 && <span>{t('registro.adviser.none')}</span>}
      {advisers && advisers.length > 0 && (
        <>
          <select value={chosen} onChange={(e) => setChosen(e.target.value)} aria-label={t('registro.adviser.label')}
            className="border border-nkz-border-strong rounded px-2.5 py-1.5 text-sm bg-nkz-surface">
            <option value="">—</option>
            {advisers.map((a) => <option key={a.id} value={a.id}>{a.nombre}</option>)}
          </select>
          <input type="date" value={day} onChange={(e) => setDay(e.target.value)} aria-label={t('registro.adviser.day')}
            className="border border-nkz-border-strong rounded px-2.5 py-1.5 text-sm bg-nkz-surface" />
          <button type="button" onClick={save} disabled={busy} className={BUTTON}>{t('registro.adviser.save')}</button>
        </>
      )}
      {error && <span className="text-nkz-danger-strong">{error}</span>}
    </div>
  );
};

/** Earlier versions of a record, read when asked for. */
export const VersionList: React.FC<{ versions: RecordVersion[] }> = ({ versions }) => {
  const { t } = useTranslation('cue');
  const reasonText = (reason: string) => {
    const key = fixedReasonKey(reason);
    return key ? t(key) : reason;
  };
  if (versions.length === 0) return <div className="text-xs text-nkz-text-secondary">{t('registro.versions.none')}</div>;
  return (
    <div className="space-y-2">
      {versions.map((v, i) => (
        <div key={i} className="text-xs text-nkz-text-secondary">
          <div className="font-medium">
            {t('registro.versions.version', { n: v.version })} · {t(versionChangeKey(v.cambio))} ({v.hasta.slice(0, 10)})
            {v.motivo ? `: ${reasonText(v.motivo)}` : ''}
          </div>
          <div>{versionText(v, (x) => { const key = efficacyKey(x); return key ? t(key) : x; })}</div>
        </div>
      ))}
    </div>
  );
};

const VersionHistory: React.FC<{ row: RegistroRow }> = ({ row }) => {
  const { t } = useTranslation('cue');
  const [versions, setVersions] = useState<RecordVersion[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);

  const show = async () => {
    setLoading(true);
    setError(false);
    try {
      setVersions((await registroApi.versions(entityIdOf(row.registro_id))).versiones);
    } catch {
      setError(true);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="mt-2 space-y-2">
      <button type="button" onClick={versions ? () => setVersions(null) : show} disabled={loading} className={BUTTON}>
        {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
        {t(versions ? 'registro.versions.hide' : 'registro.versions.show')}
      </button>
      {error && <span className="text-xs text-nkz-danger-strong">{t('registro.versions.error')}</span>}
      {versions && <VersionList versions={versions} />}
    </div>
  );
};

const PendingRow: React.FC<{ item: PendingTreatment; canRegister: boolean; onSaved: () => void }> = (
  { item, canRegister, onSaved },
) => {
  const { t } = useTranslation('cue');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const register = async () => {
    setSaving(true);
    setError(null);
    try {
      await registroApi.registerOperation(item.operacion_id);
      onSaved();
    } catch (err) {
      setError(t(registerErrorKey(err)));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-nkz-text-secondary">
      <span>
        {[isSeedUse(item) ? t('registro.seed.pendingLabel') : null,
          item.producto || (isSeedUse(item) ? null : t('registro.noProduct')), item.fecha || t('registro.pending.noDate'),
          item.parcela_nombre || item.parcela_id].filter(Boolean).join(' · ')}
      </span>
      {canRegister && (
        <button type="button" onClick={register} disabled={saving} className={BUTTON}>
          {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
          {t('registro.pending.register')}
        </button>
      )}
      {error && <span className="text-xs text-nkz-danger-strong">{error}</span>}
    </div>
  );
};

/** The treatments the register does not hold; nothing when it is known to hold them all. */
export const PendingBlock: React.FC<{ pending: Pending; canRegister: boolean; onChanged: () => void }> = (
  { pending, canRegister, onChanged },
) => {
  const { t } = useTranslation('cue');
  if (!warnBeforeExport(pending)) return null;
  return (
    <div className="bg-nkz-warning-soft border border-nkz-warning/30 rounded-lg p-3 space-y-2">
      {pending.kind === 'unknown' ? (
        <div className="text-xs text-nkz-warning-strong flex items-start gap-1">
          <AlertTriangle className="h-3.5 w-3.5 mt-0.5 flex-shrink-0" />
          <span>{t('registro.pending.unknown')}</span>
        </div>
      ) : (
        <>
          {pending.unregistered.length > 0 && (
            <div className="space-y-2">
              <div className="text-xs font-medium text-nkz-warning-strong">
                {t('registro.pending.unregistered', { n: pending.unregistered.length })}
              </div>
              {!canRegister && <div className="text-xs text-nkz-warning-strong">{t('registro.pending.askAdviser')}</div>}
              {pending.unregistered.map((item) => (
                <PendingRow key={item.operacion_id} item={item} canRegister={canRegister} onSaved={onChanged} />
              ))}
            </div>
          )}
          {pending.unfinished.length > 0 && (
            <div className="space-y-2">
              <div className="text-xs font-medium text-nkz-warning-strong">
                {t('registro.pending.unfinished', { n: pending.unfinished.length })}
              </div>
              {pending.unfinished.map((item) => (
                <PendingRow key={item.operacion_id} item={item} canRegister={false} onSaved={onChanged} />
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
};

const LandSituationForm: React.FC<{ row: RegistroRow; onSaved: () => void }> = ({ row, onSaved }) => {
  const { t } = useTranslation('cue');
  const [text, setText] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async () => {
    const invalid = landSituationError(text);
    if (invalid) {
      setError(t(`registro.landSituation.${invalid}`, { max: LAND_SITUATION_MAX }));
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await registroApi.completeLandSituation(entityIdOf(row.registro_id), text);
      onSaved();
    } catch (err) {
      setError(t(completionErrorKey(err)));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="mt-2 flex flex-wrap items-center gap-2">
      <label className="text-xs font-medium text-nkz-text-secondary" htmlFor={`situacion-${row.registro_id}`}>
        {t('registro.landSituation.label')}
      </label>
      <input
        id={`situacion-${row.registro_id}`}
        type="text"
        value={text}
        maxLength={LAND_SITUATION_MAX}
        placeholder={t('registro.landSituation.placeholder')}
        onChange={(e) => setText(e.target.value)}
        className="border border-nkz-border-strong rounded px-2.5 py-1.5 text-sm bg-nkz-surface flex-1"
      />
      <button
        type="button"
        onClick={save}
        disabled={saving}
        className="px-2.5 py-1.5 text-xs bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded hover:bg-nkz-surface-sunken flex items-center gap-1 disabled:opacity-50"
      >
        {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
        {t('registro.landSituation.save')}
      </button>
      {error && <span className="text-xs text-nkz-danger-strong">{error}</span>}
    </div>
  );
};

export const EnclosuresForm: React.FC<{ row: RegistroRow; onSaved: () => void }> = ({ row, onSaved }) => {
  const { t } = useTranslation('cue');
  const confirmed = confirmedEnclosures(row);
  const all = enclosuresOf(row);
  const [open, setOpen] = useState(confirmed.length === 0);
  const [chosen, setChosen] = useState<string[]>(confirmed);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const toggle = (ref: string) => {
    setMessage(null);
    setChosen((now) => (now.includes(ref) ? now.filter((r) => r !== ref) : [...now, ref]));
  };

  // Only ticks the boxes: the user still has to save.
  const copyLast = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const body = await registroApi.lastEnclosures(row.parcela_id as string);
      const last: string[] = Array.isArray(body?.recintos) ? body.recintos : [];
      const usable = last.filter((ref) => all.some((e) => e.referencia === ref));
      if (usable.length > 0) setChosen(usable);
      else setMessage(t('registro.enclosures.noLast'));
    } catch {
      setMessage(t('registro.enclosures.lastError'));
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (chosen.length === 0) {
      setMessage(t('registro.enclosures.empty'));
      return;
    }
    setBusy(true);
    setMessage(null);
    try {
      await registroApi.completeEnclosures(entityIdOf(row.registro_id), chosen);
      onSaved();
    } catch (err) {
      setMessage(t(completionErrorKey(err)));
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    return (
      <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-nkz-text-secondary">
        <span>{t('registro.enclosures.confirmed')}: {confirmed.join(', ')}</span>
        {exceedsEnclosures(row, confirmed) && <span className="text-nkz-warning-strong">{t('registro.enclosures.exceeds')}</span>}
        <button type="button" onClick={() => setOpen(true)} className={BUTTON}>{t('registro.enclosures.change')}</button>
      </div>
    );
  }

  return (
    <div className="mt-2 space-y-2">
      <div className="text-xs font-medium text-nkz-text-secondary">{t('registro.enclosures.label')}</div>
      {all.map((e) => (
        <label key={e.referencia} className="flex items-center gap-1.5 text-xs text-nkz-text-secondary cursor-pointer">
          <input
            type="checkbox"
            checked={chosen.includes(e.referencia)}
            onChange={() => toggle(e.referencia)}
            className="rounded border-nkz-border-strong"
          />
          {[
            e.referencia,
            e.uso,
            typeof e.solape_ha === 'number' ? t('registro.enclosures.overlap', { ha: e.solape_ha.toFixed(2) }) : null,
          ].filter(Boolean).join(' · ')}
        </label>
      ))}
      {exceedsEnclosures(row, chosen) && (
        <div className="text-xs text-nkz-warning-strong flex items-start gap-1">
          <AlertTriangle className="h-3.5 w-3.5 mt-0.5 flex-shrink-0" />
          <span>{t('registro.enclosures.exceeds')}</span>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={save} disabled={busy} className={BUTTON}>
          {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
          {t('registro.enclosures.save')}
        </button>
        {row.parcela_id && (
          <button type="button" onClick={copyLast} disabled={busy} className={BUTTON}>
            {t('registro.enclosures.copyLast')}
          </button>
        )}
        {message && <span className="text-xs text-nkz-danger-strong">{message}</span>}
      </div>
    </div>
  );
};

const RegistroCard: React.FC<{ row: RegistroRow; canManage: boolean; onChanged: () => void }> = ({ row, canManage, onChanged }) => {
  const { t } = useTranslation('cue');
  const state = row.validacion_estado ?? 'none';
  const cause = causeKey(row.validacion_causa);
  const rules = row.validacion_motivos || [];
  const missing = shownMissing(row);
  const crop = cropOrSituation(row);
  const withdrawn = row.estado_registro === 'anulado';
  const notices = noticeKeys(row);
  const efficacyText = (value: string) => {
    const key = efficacyKey(value);
    return key ? t(key) : value;
  };

  return (
    <div className={`border rounded-lg p-3 ${withdrawn ? 'bg-nkz-surface-sunken border-nkz-border' : 'bg-nkz-surface border-nkz-border'}`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="font-semibold text-nkz-text-primary text-sm">{row.producto || t('registro.noProduct')}</div>
          <div className="text-xs text-nkz-text-muted">
            {[row.numero_registro, row.fecha, row.hora_inicio, row.parcela_nombre || row.parcela_id].filter(Boolean).join(' · ')}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {withdrawn && (
            <span className="text-xs font-medium px-2 py-0.5 rounded bg-nkz-surface-sunken text-nkz-text-secondary">{t('registro.withdrawn')}</span>
          )}
          <span className={`text-xs font-medium px-2 py-0.5 rounded ${BADGE[state] || BADGE.none}`}>{t(validationKey(row))}</span>
          {isSendable(row) && (
            <span className="text-xs text-nkz-success-strong flex items-center gap-1">
              <CheckCircle className="h-3.5 w-3.5" />
              {t('registro.sendable')}
            </span>
          )}
        </div>
      </div>

      <div className="text-xs text-nkz-text-secondary mt-2 grid grid-cols-2 gap-1">
        <div>
          {t('registro.cropOrSituation')}: {crop.kind === 'none' ? '—' : crop.text}
          {crop.kind === 'situation' ? ` (${t('registro.situationTag')})` : ''}
          {row.cultivo_variedad ? ` · ${row.cultivo_variedad}` : ''}
        </div>
        <div>{t('registro.bbch')}: {row.bbch || '—'}</div>
        <div>{t('registro.dose')}: {row.dosis != null ? `${row.dosis} ${row.unidad_dosis || ''}` : '—'}</div>
        <div>{t('registro.area')}: {row.superficie_tratada_ha != null ? `${row.superficie_tratada_ha} ha` : '—'}</div>
        {row.cantidad_total != null && <div>{t('registro.total')}: {row.cantidad_total} {row.cantidad_total_unidad}</div>}
        {row.eficacia && <div>{t('registro.efficacy.label')}: {efficacyText(row.eficacia)}</div>}
        {row.observaciones && <div>{t('registro.remarks')}: {row.observaciones}</div>}
        {row.semilla_tratada && row.semilla_tratada.length > 0 && (
          <div>{t('registro.seed.treatedSeed')}: {row.semilla_tratada.join(', ')}</div>
        )}
      </div>

      {(cause || rules.length > 0) && (
        <div className="mt-2 text-xs text-nkz-warning-strong flex items-start gap-1">
          <AlertTriangle className="h-3.5 w-3.5 mt-0.5 flex-shrink-0" />
          <span>{[cause ? t(cause) : null, ...rules.map((r) => t(ruleKey(r)))].filter(Boolean).join(' · ')}</span>
        </div>
      )}

      {row.cosecha_no_antes_de && !withdrawn && (
        <div className="mt-1 text-xs text-nkz-text-secondary">
          {t('registro.harvestNotBefore', { date: row.cosecha_no_antes_de })}
        </div>
      )}

      {missing.length > 0 && !withdrawn && (
        <div className="mt-1 text-xs text-nkz-danger-strong">
          {t('registro.missingLabel')}: {missing.map((m) => t(missingKey(m))).join(', ')}
        </div>
      )}

      {row.copia_legal !== 'presente' && !withdrawn && (
        <div className="mt-1 text-xs text-nkz-text-secondary">{t(`registro.legalCopy.${row.copia_legal}`)}</div>
      )}

      {notices.length > 0 && (
        <div className="mt-1 text-xs text-nkz-text-secondary">{notices.map((key) => t(key)).join(' · ')}</div>
      )}

      {row.asesor_nombre && (
        <div className="mt-1 text-xs text-nkz-text-secondary">
          {t('registro.adviser.label')}: {row.asesor_nombre}{row.asesor_validado_el ? ` (${row.asesor_validado_el})` : ''}
        </div>
      )}
      {canManage && statesTheRest(row) && row.copia_legal === 'presente' && !withdrawn && (
        <AdviserForm key={`${row.version}`} row={row} onSaved={onChanged} />
      )}

      {canChooseEnclosures(row) && <EnclosuresForm row={row} onSaved={onChanged} />}

      {needsLandSituation(row) && <LandSituationForm row={row} onSaved={onChanged} />}

      {withdrawn && row.baja_motivo && (
        <div className="mt-1 text-xs text-nkz-text-secondary">
          {t('registro.move.withdrawnBecause')}: {row.baja_motivo}{row.baja_fecha ? ` (${row.baja_fecha.slice(0, 10)})` : ''}
        </div>
      )}

      <VersionHistory key={`${row.version}-${row.estado_registro}`} row={row} />

      {canManage && <MoveRecordForm key={row.estado_registro} row={row} onSaved={onChanged} />}
    </div>
  );
};

/** One use of treated seed, as the register fixed it: product, number, seed lot and kilograms. */
export const SeedUseCard: React.FC<{ row: RegistroRow; canManage: boolean; onChanged: () => void }> = ({ row, canManage, onChanged }) => {
  const { t } = useTranslation('cue');
  const missing = shownMissing(row);
  const crop = cropOrSituation(row);
  const withdrawn = row.estado_registro === 'anulado';
  const notices = seedNoticeKeys(row);
  return (
    <div className={`border rounded-lg p-3 ${withdrawn ? 'bg-nkz-surface-sunken border-nkz-border' : 'bg-nkz-surface border-nkz-border'}`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="font-semibold text-nkz-text-primary text-sm">{row.producto || t('registro.noProduct')}</div>
          <div className="text-xs text-nkz-text-muted">{[t('registro.seed.use'), row.numero_registro].filter(Boolean).join(' · ')}</div>
        </div>
        {withdrawn && (
          <span className="text-xs font-medium px-2 py-0.5 rounded bg-nkz-surface-sunken text-nkz-text-secondary">{t('registro.withdrawn')}</span>
        )}
      </div>
      <div className="text-xs text-nkz-text-secondary mt-2 grid grid-cols-2 gap-1">
        <div>
          {t('registro.cropOrSituation')}: {crop.kind === 'none' ? '—' : crop.text}
          {row.cultivo_variedad ? ` · ${row.cultivo_variedad}` : ''}
        </div>
        <div>{t('registro.seed.lot')}: {row.semilla_lote || '—'}</div>
        <div>{t('registro.seed.kg')}: {row.semilla_kg != null ? `${row.semilla_kg} kg` : '—'}</div>
      </div>
      {missing.length > 0 && !withdrawn && (
        <div className="mt-1 text-xs text-nkz-danger-strong">
          {t('registro.missingLabel')}: {missing.map((m) => t(missingKey(m))).join(', ')}
        </div>
      )}
      {row.copia_legal !== 'presente' && !withdrawn && (
        <div className="mt-1 text-xs text-nkz-text-secondary">{t(`registro.legalCopy.${row.copia_legal}`)}</div>
      )}
      <div className="mt-1 text-xs text-nkz-text-secondary">{[...notices, 'registro.seed.notSent'].map((key) => t(key)).join(' · ')}</div>
      {canChooseEnclosures(row) && <EnclosuresForm row={row} onSaved={onChanged} />}
      {withdrawn && row.baja_motivo && (
        <div className="mt-1 text-xs text-nkz-text-secondary">
          {t('registro.move.withdrawnBecause')}: {row.baja_motivo}{row.baja_fecha ? ` (${row.baja_fecha.slice(0, 10)})` : ''}
        </div>
      )}
      <VersionHistory key={`${row.version}-${row.estado_registro}`} row={row} />
      {canManage && <MoveRecordForm key={row.estado_registro} row={row} onSaved={onChanged} />}
    </div>
  );
};

/** The uses of treated seed under their sowing: never listed among the treatments. */
export const SeedUsesBlock: React.FC<{ rows: RegistroRow[]; canManage: boolean; onChanged: () => void }> = ({ rows, canManage, onChanged }) => {
  const { t } = useTranslation('cue');
  const groups = seedUsesBySowing(rows);
  if (groups.length === 0) return null;
  return (
    <div className="space-y-2">
      <div className="text-sm font-semibold text-nkz-text-primary">{t('registro.seed.title')}</div>
      {groups.map(({ sowing, uses }) => (
        <div key={sowing} className="space-y-2">
          <div className="text-xs text-nkz-text-secondary">
            {[t('registro.seed.sowing'), uses[0].fecha, uses[0].parcela_nombre || uses[0].parcela_id].filter(Boolean).join(' · ')}
          </div>
          {uses.map((row) => (
            <SeedUseCard key={row.registro_id} row={row} canManage={canManage} onChanged={onChanged} />
          ))}
        </div>
      ))}
    </div>
  );
};

export const RegistroFitosanitarioPanel: React.FC<{ draft: DirectDraft }> = ({ draft }) => {
  const { t } = useTranslation('cue');
  const currentYear = new Date().getFullYear();
  const years = Array.from({ length: 6 }, (_, i) => currentYear - i);

  const [campaign, setCampaign] = useState<number>(currentYear);
  const [rows, setRows] = useState<RegistroRow[]>([]);
  const [pending, setPending] = useState<Pending | null>(null);
  const [confirmFormat, setConfirmFormat] = useState<'csv' | 'json' | null>(null);
  const canManage = useCanManageRecords();
  const [loading, setLoading] = useState(false);
  const [exporting, setExporting] = useState<'csv' | 'json' | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    setConfirmFormat(null);
    try {
      const body = await registroApi.listCampaign(campaign);
      setRows(rowsOf(body));
      setPending(pendingOf(body));
    } catch {
      setRows([]);
      setPending(null);
      setError(t('registro.loadError'));
    } finally {
      setLoading(false);
    }
  }, [campaign, t]);

  useEffect(() => {
    load();
  }, [load]);

  const askDownload = (format: 'csv' | 'json') => {
    if (pending && !warnBeforeExport(pending)) void download(format);
    else setConfirmFormat(format);
  };

  const download = async (format: 'csv' | 'json') => {
    setConfirmFormat(null);
    setExporting(format);
    setError(null);
    try {
      await registroApi.downloadCampaign(campaign, format);
    } catch {
      setError(t('registro.exportError'));
    } finally {
      setExporting(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="bg-nkz-accent-soft border border-nkz-accent-light rounded-lg p-3 text-xs text-nkz-accent-strong flex items-start gap-2">
        <ShieldCheck className="h-4 w-4 text-cyan-600 mt-0.5 flex-shrink-0" />
        <span>{t('registro.notice')}</span>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 bg-nkz-surface border border-nkz-border rounded-lg p-3">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2">
            <label className="text-xs font-medium text-nkz-text-secondary">{t('notebook.campaign')}</label>
            <select
              value={campaign}
              onChange={(e) => setCampaign(Number(e.target.value))}
              className="border border-nkz-border-strong rounded px-2.5 py-1.5 text-sm bg-nkz-surface"
            >
              {years.map((y) => (
                <option key={y} value={y}>{y}</option>
              ))}
            </select>
          </div>
          <button
            type="button"
            onClick={load}
            disabled={loading}
            className="px-2.5 py-1.5 text-xs bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded hover:bg-nkz-surface-sunken flex items-center gap-1 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            {t('notebook.refresh')}
          </button>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => askDownload('csv')}
            disabled={loading || exporting !== null}
            className="px-3 py-1.5 text-xs font-medium bg-nkz-success-strong text-nkz-text-on-status rounded flex items-center gap-1.5 disabled:opacity-50"
          >
            {exporting === 'csv' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FileSpreadsheet className="h-3.5 w-3.5" />}
            {t('registro.exportCsv')}
          </button>
          <button
            type="button"
            onClick={() => askDownload('json')}
            disabled={loading || exporting !== null}
            className="px-3 py-1.5 text-xs font-medium bg-nkz-accent-base text-nkz-text-on-accent rounded hover:bg-nkz-accent-strong flex items-center gap-1.5 disabled:opacity-50"
          >
            {exporting === 'json' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
            {t('registro.exportJson')}
          </button>
        </div>
      </div>

      {error && (
        <div className="bg-nkz-danger-soft border border-nkz-danger/30 rounded p-3 flex items-center gap-2 text-sm text-nkz-danger-strong">
          <AlertCircle className="h-4 w-4 text-nkz-danger flex-shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {confirmFormat && (
        <div className="bg-nkz-warning-soft border border-nkz-warning/30 rounded-lg p-3 flex flex-wrap items-center gap-2 text-xs text-nkz-warning-strong">
          <AlertTriangle className="h-3.5 w-3.5 mt-0.5 flex-shrink-0" />
          <span>
            {pending?.kind === 'known'
              ? t('registro.pending.exportWarning', { n: pending.unregistered.length + pending.unfinished.length })
              : t('registro.pending.unknown')}
          </span>
          <button type="button" onClick={() => download(confirmFormat)} className={BUTTON}>
            {t('registro.pending.exportAnyway')}
          </button>
          <button type="button" onClick={() => setConfirmFormat(null)} className={BUTTON}>{t('registro.move.cancel')}</button>
        </div>
      )}

      {!loading && pending && <PendingBlock pending={pending} canRegister={canManage} onChanged={load} />}

      {!loading && !error && (
        <DirectRecordsBlock rows={rows} canManage={canManage} draft={draft} onChanged={load}
          renderFooter={(row) => (
            <>
              {canManage && <CompleteDirectForm key={`complete-${row.version}`} row={row} onSaved={load} />}
              <VersionHistory key={`${row.version}-${row.estado_registro}`} row={row} />
              {canManage && <MoveRecordForm key={row.estado_registro} row={row} onSaved={load} />}
            </>
          )} />
      )}

      {loading ? (
        <div className="flex justify-center py-8">
          <Loader2 className="h-6 w-6 animate-spin text-nkz-accent-base" />
        </div>
      ) : !error && rows.length === 0 ? (
        <div className="text-center py-12 text-nkz-text-muted text-sm">{t('registro.empty')}</div>
      ) : (
        <div className="space-y-4">
          <div className="space-y-2">
            {rows.filter((row) => !isSeedUse(row) && !isDirect(row)).map((row) => (
              <RegistroCard key={row.registro_id} row={row} canManage={canManage} onChanged={load} />
            ))}
          </div>
          <SeedUsesBlock rows={rows} canManage={canManage} onChanged={load} />
        </div>
      )}
    </div>
  );
};
