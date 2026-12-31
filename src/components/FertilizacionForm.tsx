import React, { useState, useEffect } from 'react';
import { Loader2, AlertCircle, CheckCircle, ArrowLeft } from 'lucide-react';
import { useTranslation } from '@nekazari/sdk';
import { fertilizacionesApi, explotacionesApi } from '../services/cueApi';

interface FertilizacionFormProps {
  onSaved: () => void;
  fertilizacion?: any;
}

interface FormData {
  parcela_id: string;
  tipo: string;
  dosis_kg_ha: string;
  contenido_n_pct: string;
  contenido_p_pct: string;
  fecha: string;
}

const emptyForm: FormData = {
  parcela_id: '',
  tipo: 'mineral',
  dosis_kg_ha: '',
  contenido_n_pct: '',
  contenido_p_pct: '',
  fecha: '',
};

export const FertilizacionForm: React.FC<FertilizacionFormProps> = ({ onSaved, fertilizacion }) => {
  const { t } = useTranslation('cue');
  const [formData, setFormData] = useState<FormData>(emptyForm);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);

  const [parcelas, setParcelas] = useState<any[]>([]);
  const [loadingParcelas, setLoadingParcelas] = useState(false);

  const isEdit = !!fertilizacion;

  const tipoLabels: Record<string, string> = {
    mineral: t('fertilisation.typeMineral'),
    orgánico: t('fertilisation.typeOrganic'),
    estiércol: t('fertilisation.typeManure'),
    purín: t('fertilisation.typeSlurry'),
    compost: t('fertilisation.typeCompost'),
  };

  useEffect(() => {
    if (fertilizacion) {
      setFormData({
        parcela_id: fertilizacion.parcela_id || '',
        tipo: fertilizacion.tipo || 'mineral',
        dosis_kg_ha: fertilizacion.dosis_kg_ha !== undefined ? String(fertilizacion.dosis_kg_ha) : '',
        contenido_n_pct: fertilizacion.contenido_n_pct !== undefined ? String(fertilizacion.contenido_n_pct) : '',
        contenido_p_pct: fertilizacion.contenido_p_pct !== undefined ? String(fertilizacion.contenido_p_pct) : '',
        fecha: fertilizacion.fecha || '',
      });
    }
  }, [fertilizacion]);

  useEffect(() => {
    setLoadingParcelas(true);
    explotacionesApi.list()
      .then(farms => {
        const allParcelas: any[] = [];
        Promise.all(farms.map(f => explotacionesApi.listParcelas(f.id)))
          .then(results => {
            results.forEach(parcelas => allParcelas.push(...(Array.isArray(parcelas) ? parcelas : [])));
            setParcelas(allParcelas);
            setLoadingParcelas(false);
          });
      })
      .catch(() => setLoadingParcelas(false));
  }, []);

  const updateField = (field: keyof FormData, value: string) => {
    setFormData(prev => ({ ...prev, [field]: value }));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccess(false);

    if (!formData.parcela_id.trim()) {
      setError(t('fertilisation.parcelRequired'));
      return;
    }

    setSaving(true);
    try {
      const payload: Record<string, any> = {
        parcela_id: formData.parcela_id,
        tipo: formData.tipo,
        dosis_kg_ha: formData.dosis_kg_ha ? parseFloat(formData.dosis_kg_ha) : undefined,
        contenido_n_pct: formData.contenido_n_pct ? parseFloat(formData.contenido_n_pct) : undefined,
        contenido_p_pct: formData.contenido_p_pct ? parseFloat(formData.contenido_p_pct) : undefined,
        fecha: formData.fecha || undefined,
      };

      // Clean up undefined values
      Object.keys(payload).forEach(k => { if (payload[k] === undefined) delete payload[k]; });

      if (isEdit && fertilizacion?.id) {
        await fertilizacionesApi.update(fertilizacion.id, payload);
      } else {
        await fertilizacionesApi.create(payload);
      }

      setSuccess(true);
      setTimeout(() => onSaved(), 1500);
    } catch (err: any) {
      setError(err?.error || err?.message || (err?.detail && typeof err.detail === 'string' ? err.detail : null) || t('fertilisation.saveError'));
    } finally {
      setSaving(false);
    }
  };

  return React.createElement('div', { className: 'space-y-4' },
    // Header
    React.createElement('div', { className: 'flex items-center gap-2' },
      React.createElement('button', {
        onClick: onSaved,
        className: 'text-nkz-text-muted hover:text-nkz-text-primary p-1',
      },
        React.createElement(ArrowLeft, { className: 'h-5 w-5' })
      ),
      React.createElement('h3', { className: 'text-lg font-semibold text-nkz-text-primary' },
        isEdit ? t('fertilisation.titleEdit') : t('fertilisation.titleNew')
      )
    ),

    // Error
    error
      ? React.createElement('div', { className: 'bg-nkz-danger-soft border border-nkz-danger/30 rounded p-3 flex items-center gap-2' },
          React.createElement(AlertCircle, { className: 'h-5 w-5 text-nkz-danger-strong flex-shrink-0' }),
          React.createElement('span', { className: 'text-nkz-danger-strong text-sm' }, error)
        )
      : null,

    // Success
    success
      ? React.createElement('div', { className: 'bg-nkz-success-soft border border-nkz-success/30 rounded p-3 flex items-center gap-2' },
          React.createElement(CheckCircle, { className: 'h-5 w-5 text-nkz-success-strong flex-shrink-0' }),
          React.createElement('span', { className: 'text-nkz-success-strong text-sm' }, t('fertilisation.saved'))
        )
      : null,

    // Form
    React.createElement('form', { onSubmit: handleSubmit, className: 'space-y-3' },
      // parcela_id — dropdown from explotaciones
      React.createElement('div', null,
        React.createElement('label', { className: 'block text-sm font-medium text-nkz-text-secondary mb-1' },
          t('fertilisation.parcelId'), React.createElement('span', { className: 'text-nkz-danger-strong' }, '*')
        ),
        React.createElement('select', {
          value: formData.parcela_id,
          onChange: (e: React.ChangeEvent<HTMLSelectElement>) => updateField('parcela_id', e.target.value),
          className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded px-3 py-2 w-full text-sm',
          disabled: loadingParcelas,
        },
          React.createElement('option', { value: '' }, loadingParcelas ? t('fertilisation.loadingParcels') : t('fertilisation.selectParcel')),
          ...parcelas.map(p =>
            React.createElement('option', {
              key: p.id || p.orion_entity_id,
              value: p.id
            }, `${p.name || p.nombre || t('common.unnamed')} (${p.hasCrop || p.cultivo || t('fertilisation.noCrop')})`)
          )
        )
      ),

      // tipo
      React.createElement('div', null,
        React.createElement('label', { className: 'block text-sm font-medium text-nkz-text-secondary mb-1' }, t('fertilisation.type')),
        React.createElement('select', {
          className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded px-3 py-2 w-full',
          value: formData.tipo,
          onChange: (e: React.ChangeEvent<HTMLSelectElement>) => updateField('tipo', e.target.value),
        },
          Object.entries(tipoLabels).map(([value, label]) => React.createElement('option', { key: value, value }, label))
        )
      ),

      // dosis_kg_ha
      React.createElement('div', null,
        React.createElement('label', { className: 'block text-sm font-medium text-nkz-text-secondary mb-1' }, t('fertilisation.rate')),
        React.createElement('input', {
          type: 'number',
          step: '0.01',
          className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded px-3 py-2 w-full',
          value: formData.dosis_kg_ha,
          onChange: (e: React.ChangeEvent<HTMLInputElement>) => updateField('dosis_kg_ha', e.target.value),
          placeholder: '0.00',
        })
      ),

      // contenido_n_pct + contenido_p_pct (row)
      React.createElement('div', { className: 'grid grid-cols-2 gap-3' },
        React.createElement('div', null,
          React.createElement('label', { className: 'block text-sm font-medium text-nkz-text-secondary mb-1' }, t('fertilisation.nitrogenContent')),
          React.createElement('input', {
            type: 'number',
            step: '0.1',
            min: '0',
            max: '100',
            className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded px-3 py-2 w-full',
            value: formData.contenido_n_pct,
            onChange: (e: React.ChangeEvent<HTMLInputElement>) => updateField('contenido_n_pct', e.target.value),
            placeholder: '0.0',
          })
        ),
        React.createElement('div', null,
          React.createElement('label', { className: 'block text-sm font-medium text-nkz-text-secondary mb-1' }, t('fertilisation.phosphorusContent')),
          React.createElement('input', {
            type: 'number',
            step: '0.1',
            min: '0',
            max: '100',
            className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded px-3 py-2 w-full',
            value: formData.contenido_p_pct,
            onChange: (e: React.ChangeEvent<HTMLInputElement>) => updateField('contenido_p_pct', e.target.value),
            placeholder: '0.0',
          })
        )
      ),

      // fecha
      React.createElement('div', null,
        React.createElement('label', { className: 'block text-sm font-medium text-nkz-text-secondary mb-1' }, t('fertilisation.applicationDate')),
        React.createElement('input', {
          type: 'date',
          className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded px-3 py-2 w-full',
          value: formData.fecha,
          onChange: (e: React.ChangeEvent<HTMLInputElement>) => updateField('fecha', e.target.value),
        })
      ),

      // Submit
      React.createElement('div', { className: 'flex gap-2 pt-2' },
        React.createElement('button', {
          type: 'button',
          onClick: onSaved,
          className: 'border border-nkz-border-strong text-nkz-text-secondary px-4 py-2 rounded hover:bg-nkz-surface-sunken',
          disabled: saving,
        }, t('common.cancel')),
        React.createElement('button', {
          type: 'submit',
          className: 'bg-nkz-accent-base text-nkz-text-on-accent px-4 py-2 rounded hover:bg-nkz-accent-strong flex items-center gap-2 disabled:opacity-50',
          disabled: saving || success,
        },
          saving ? React.createElement(Loader2, { className: 'h-4 w-4 animate-spin' }) : null,
          saving ? t('common.saving') : (isEdit ? t('common.update') : t('common.save'))
        )
      )
    )
  );
};
