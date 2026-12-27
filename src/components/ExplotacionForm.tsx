import React, { useState } from 'react';
import { Loader2, AlertCircle, CheckCircle, ArrowLeft } from 'lucide-react';
import { useTranslation } from '@nekazari/sdk';
import { explotacionesApi } from '../services/cueApi';
import { emptyFarmForm, farmErrorKey, farmFormFromView, farmPayload, FarmForm, HolderForm } from '../lib/farm';

interface ExplotacionFormProps {
  onSaved: () => void;
  explotacion?: any;
}

type FarmField = Exclude<keyof FarmForm, 'titular'>;
type HolderField = Exclude<keyof HolderForm, 'tipo_persona'>;

const INPUT = 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded px-3 py-2 w-full';
const LABEL = 'block text-sm font-medium text-nkz-text-secondary mb-1';

// The farm and its holder (PND-773): block 1 of the campaign notebook. One farm per tenant.
export const ExplotacionForm: React.FC<ExplotacionFormProps> = ({ onSaved, explotacion }) => {
  const { t } = useTranslation('cue');
  const [form, setForm] = useState<FarmForm>(() => (explotacion ? farmFormFromView(explotacion) : emptyFarmForm()));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);
  const isEdit = !!explotacion;

  const setFarm = (field: FarmField, value: string) => setForm(prev => ({ ...prev, [field]: value }));
  const setHolder = (field: keyof HolderForm, value: string) =>
    setForm(prev => ({ ...prev, titular: { ...prev.titular, [field]: value } }));

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccess(false);
    if (!form.nombre.trim()) {
      setError(t('farm.errors.nombre_obligatorio'));
      return;
    }
    setSaving(true);
    try {
      const payload = farmPayload(form);
      if (isEdit && explotacion?.id) await explotacionesApi.update(explotacion.id, payload);
      else await explotacionesApi.create(payload);
      setSuccess(true);
      setTimeout(() => onSaved(), 1500);
    } catch (err: any) {
      setError(t(farmErrorKey(err)));
    } finally {
      setSaving(false);
    }
  };

  const farmInput = (field: FarmField, type = 'text') =>
    React.createElement('div', null,
      React.createElement('label', { className: LABEL }, t(`farm.fields.${field}`),
        field === 'nombre' ? React.createElement('span', { className: 'text-nkz-danger-strong' }, ' *') : null),
      React.createElement('input', {
        type, className: INPUT, value: form[field],
        onChange: (ev: React.ChangeEvent<HTMLInputElement>) => setFarm(field, ev.target.value),
        required: field === 'nombre',
      }));

  const holderInput = (field: HolderField, type = 'text') =>
    React.createElement('div', null,
      React.createElement('label', { className: LABEL }, t(`farm.holder.${field}`)),
      React.createElement('input', {
        type, className: INPUT, value: form.titular[field], autoComplete: 'off',
        onChange: (ev: React.ChangeEvent<HTMLInputElement>) => setHolder(field, ev.target.value),
      }));

  const row = (...children: React.ReactNode[]) =>
    React.createElement('div', { className: 'grid grid-cols-2 gap-3' }, ...children);

  return React.createElement('div', { className: 'space-y-4' },
    React.createElement('div', { className: 'flex items-center gap-2' },
      React.createElement('button', { type: 'button', onClick: onSaved, className: 'text-nkz-text-muted hover:text-nkz-text-primary p-1' },
        React.createElement(ArrowLeft, { className: 'h-5 w-5' })),
      React.createElement('h3', { className: 'text-lg font-semibold text-nkz-text-primary' },
        t(isEdit ? 'farm.titleEdit' : 'farm.titleNew'))),
    error
      ? React.createElement('div', { className: 'bg-nkz-danger-soft border border-nkz-danger/30 rounded p-3 flex items-center gap-2' },
          React.createElement(AlertCircle, { className: 'h-5 w-5 text-nkz-danger-strong flex-shrink-0' }),
          React.createElement('span', { className: 'text-nkz-danger-strong text-sm' }, error))
      : null,
    success
      ? React.createElement('div', { className: 'bg-nkz-success-soft border border-nkz-success/30 rounded p-3 flex items-center gap-2' },
          React.createElement(CheckCircle, { className: 'h-5 w-5 text-nkz-success-strong flex-shrink-0' }),
          React.createElement('span', { className: 'text-nkz-success-strong text-sm' }, t('farm.saved')))
      : null,
    React.createElement('form', { onSubmit: handleSubmit, className: 'space-y-3' },
      React.createElement('h4', { className: 'font-medium text-nkz-text-primary' }, t('farm.sectionFarm')),
      farmInput('nombre'),
      farmInput('descripcion'),
      farmInput('calle'),
      row(farmInput('cp'), farmInput('municipio')),
      row(farmInput('provincia'), farmInput('regepa')),
      farmInput('cif_entidad_habilitada'),
      row(farmInput('lng'), farmInput('lat')),
      React.createElement('h4', { className: 'font-medium text-nkz-text-primary pt-2' }, t('farm.sectionHolder')),
      React.createElement('p', { className: 'text-xs text-nkz-text-muted' }, t('farm.holderHint')),
      React.createElement('div', null,
        React.createElement('label', { className: LABEL }, t('farm.holder.tipo_persona')),
        React.createElement('select', {
          className: INPUT, value: form.titular.tipo_persona,
          onChange: (ev: React.ChangeEvent<HTMLSelectElement>) => setHolder('tipo_persona', ev.target.value),
        },
          React.createElement('option', { value: 'fisica' }, t('farm.holder.fisica')),
          React.createElement('option', { value: 'juridica' }, t('farm.holder.juridica')))),
      row(holderInput('nif'), holderInput('nombre_o_razon_social')),
      holderInput('apellidos'),
      holderInput('domicilio'),
      row(holderInput('cp'), holderInput('municipio')),
      row(holderInput('provincia'), holderInput('telefono', 'tel')),
      holderInput('email', 'email'),
      row(holderInput('representante_nif'), holderInput('representante_nombre')),
      React.createElement('button', {
        type: 'submit', disabled: saving || success,
        className: 'bg-nkz-accent-base text-nkz-text-on-accent px-4 py-2 rounded hover:bg-nkz-accent-strong disabled:opacity-50 flex items-center gap-2',
      },
        saving ? React.createElement(Loader2, { className: 'h-4 w-4 animate-spin' }) : null,
        t(isEdit ? 'farm.saveChanges' : 'farm.create'))));
};
