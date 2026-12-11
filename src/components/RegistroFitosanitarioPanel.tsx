import React, { useCallback, useEffect, useState } from 'react';
import { useTranslation } from '@nekazari/sdk';
import { AlertCircle, AlertTriangle, CheckCircle, Download, FileSpreadsheet, Loader2, RefreshCw, ShieldCheck } from 'lucide-react';
import { registroApi } from '../services/cueApi';
import {
  LAND_SITUATION_MAX, RegistroRow, canChooseEnclosures, causeKey, completionErrorKey, confirmedEnclosures,
  cropOrSituation, enclosuresOf, entityIdOf, exceedsEnclosures, isSendable,
  landSituationError, missingKey, missingOf, needsLandSituation, ruleKey, rowsOf, validationKey,
} from '../lib/registro';

const BADGE: Record<string, string> = {
  valido: 'bg-green-100 text-green-800',
  no_valido: 'bg-nkz-danger-soft text-nkz-danger-strong',
  no_validado: 'bg-amber-100 text-amber-800',
  none: 'bg-nkz-bg-muted text-gray-600',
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
      <label className="text-xs font-medium text-gray-700" htmlFor={`situacion-${row.registro_id}`}>
        {t('registro.landSituation.label')}
      </label>
      <input
        id={`situacion-${row.registro_id}`}
        type="text"
        value={text}
        maxLength={LAND_SITUATION_MAX}
        placeholder={t('registro.landSituation.placeholder')}
        onChange={(e) => setText(e.target.value)}
        className="border border-nkz-border-strong rounded px-2.5 py-1.5 text-sm bg-white flex-1"
      />
      <button
        type="button"
        onClick={save}
        disabled={saving}
        className="px-2.5 py-1.5 text-xs border border-nkz-border-strong rounded hover:bg-nkz-surface-sunken flex items-center gap-1 disabled:opacity-50"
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

  const button = 'px-2.5 py-1.5 text-xs border border-nkz-border-strong rounded hover:bg-nkz-surface-sunken flex items-center gap-1 disabled:opacity-50';

  if (!open) {
    return (
      <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-gray-700">
        <span>{t('registro.enclosures.confirmed')}: {confirmed.join(', ')}</span>
        {exceedsEnclosures(row, confirmed) && <span className="text-amber-800">{t('registro.enclosures.exceeds')}</span>}
        <button type="button" onClick={() => setOpen(true)} className={button}>{t('registro.enclosures.change')}</button>
      </div>
    );
  }

  return (
    <div className="mt-2 space-y-2">
      <div className="text-xs font-medium text-gray-700">{t('registro.enclosures.label')}</div>
      {all.map((e) => (
        <label key={e.referencia} className="flex items-center gap-1.5 text-xs text-gray-700 cursor-pointer">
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
        <div className="text-xs text-amber-800 flex items-start gap-1">
          <AlertTriangle className="h-3.5 w-3.5 mt-0.5 flex-shrink-0" />
          <span>{t('registro.enclosures.exceeds')}</span>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={save} disabled={busy} className={button}>
          {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
          {t('registro.enclosures.save')}
        </button>
        {row.parcela_id && (
          <button type="button" onClick={copyLast} disabled={busy} className={button}>
            {t('registro.enclosures.copyLast')}
          </button>
        )}
        {message && <span className="text-xs text-nkz-danger-strong">{message}</span>}
      </div>
    </div>
  );
};

const RegistroCard: React.FC<{ row: RegistroRow; onChanged: () => void }> = ({ row, onChanged }) => {
  const { t } = useTranslation('cue');
  const state = row.validacion_estado ?? 'none';
  const cause = causeKey(row.validacion_causa);
  const rules = row.validacion_motivos || [];
  const missing = missingOf(row);
  const crop = cropOrSituation(row);
  const withdrawn = row.estado_registro === 'anulado';

  return (
    <div className={`border rounded-lg p-3 ${withdrawn ? 'bg-nkz-surface-sunken border-nkz-border' : 'bg-white border-nkz-border'}`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="font-semibold text-gray-900 text-sm">{row.producto || t('registro.noProduct')}</div>
          <div className="text-xs text-gray-500">
            {[row.numero_registro, row.fecha, row.hora_inicio, row.parcela_nombre || row.parcela_id].filter(Boolean).join(' · ')}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {withdrawn && (
            <span className="text-xs font-medium px-2 py-0.5 rounded bg-gray-200 text-gray-700">{t('registro.withdrawn')}</span>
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

      <div className="text-xs text-gray-700 mt-2 grid grid-cols-2 gap-1">
        <div>
          {t('registro.cropOrSituation')}: {crop.kind === 'none' ? '—' : crop.text}
          {crop.kind === 'situation' ? ` (${t('registro.situationTag')})` : ''}
        </div>
        <div>{t('registro.bbch')}: {row.bbch || '—'}</div>
        <div>{t('registro.dose')}: {row.dosis != null ? `${row.dosis} ${row.unidad_dosis || ''}` : '—'}</div>
        <div>{t('registro.area')}: {row.superficie_tratada_ha != null ? `${row.superficie_tratada_ha} ha` : '—'}</div>
      </div>

      {(cause || rules.length > 0) && (
        <div className="mt-2 text-xs text-amber-800 flex items-start gap-1">
          <AlertTriangle className="h-3.5 w-3.5 mt-0.5 flex-shrink-0" />
          <span>{[cause ? t(cause) : null, ...rules.map((r) => t(ruleKey(r)))].filter(Boolean).join(' · ')}</span>
        </div>
      )}

      {row.cosecha_no_antes_de && !withdrawn && (
        <div className="mt-1 text-xs text-gray-700">
          {t('registro.harvestNotBefore', { date: row.cosecha_no_antes_de })}
        </div>
      )}

      {missing.length > 0 && !withdrawn && (
        <div className="mt-1 text-xs text-nkz-danger-strong">
          {t('registro.missingLabel')}: {missing.map((m) => t(missingKey(m))).join(', ')}
        </div>
      )}

      {row.copia_legal !== 'presente' && !withdrawn && (
        <div className="mt-1 text-xs text-gray-600">{t(`registro.legalCopy.${row.copia_legal}`)}</div>
      )}

      {canChooseEnclosures(row) && <EnclosuresForm row={row} onSaved={onChanged} />}

      {needsLandSituation(row) && <LandSituationForm row={row} onSaved={onChanged} />}
    </div>
  );
};

export const RegistroFitosanitarioPanel: React.FC = () => {
  const { t } = useTranslation('cue');
  const currentYear = new Date().getFullYear();
  const years = Array.from({ length: 6 }, (_, i) => currentYear - i);

  const [campaign, setCampaign] = useState<number>(currentYear);
  const [rows, setRows] = useState<RegistroRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [exporting, setExporting] = useState<'csv' | 'json' | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setRows(rowsOf(await registroApi.listCampaign(campaign)));
    } catch {
      setRows([]);
      setError(t('registro.loadError'));
    } finally {
      setLoading(false);
    }
  }, [campaign, t]);

  useEffect(() => {
    load();
  }, [load]);

  const download = async (format: 'csv' | 'json') => {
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

      <div className="flex flex-wrap items-center justify-between gap-3 bg-white border border-nkz-border rounded-lg p-3">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2">
            <label className="text-xs font-medium text-gray-700">{t('notebook.campaign')}</label>
            <select
              value={campaign}
              onChange={(e) => setCampaign(Number(e.target.value))}
              className="border border-nkz-border-strong rounded px-2.5 py-1.5 text-sm bg-white"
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
            className="px-2.5 py-1.5 text-xs border border-nkz-border-strong rounded hover:bg-nkz-surface-sunken flex items-center gap-1 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            {t('notebook.refresh')}
          </button>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => download('csv')}
            disabled={loading || exporting !== null}
            className="px-3 py-1.5 text-xs font-medium bg-nkz-success-strong text-white rounded flex items-center gap-1.5 disabled:opacity-50"
          >
            {exporting === 'csv' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FileSpreadsheet className="h-3.5 w-3.5" />}
            {t('registro.exportCsv')}
          </button>
          <button
            type="button"
            onClick={() => download('json')}
            disabled={loading || exporting !== null}
            className="px-3 py-1.5 text-xs font-medium bg-nkz-accent-base text-white rounded hover:bg-nkz-accent-strong flex items-center gap-1.5 disabled:opacity-50"
          >
            {exporting === 'json' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
            {t('registro.exportJson')}
          </button>
        </div>
      </div>

      {error && (
        <div className="bg-red-50 border border-red-200 rounded p-3 flex items-center gap-2 text-sm text-nkz-danger-strong">
          <AlertCircle className="h-4 w-4 text-nkz-danger flex-shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {loading ? (
        <div className="flex justify-center py-8">
          <Loader2 className="h-6 w-6 animate-spin text-nkz-accent-base" />
        </div>
      ) : !error && rows.length === 0 ? (
        <div className="text-center py-12 text-gray-400 text-sm">{t('registro.empty')}</div>
      ) : (
        <div className="space-y-2">
          {rows.map((row) => (
            <RegistroCard key={row.registro_id} row={row} onChanged={load} />
          ))}
        </div>
      )}
    </div>
  );
};
