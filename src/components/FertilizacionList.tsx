import React, { useState, useEffect, useCallback } from 'react';
import { Search, Loader2, AlertCircle, Plus } from 'lucide-react';
import { useTranslation } from '@nekazari/sdk';
import { fertilizacionesApi } from '../services/cueApi';
import { shownFailure } from '../lib/failure';

interface FertilizacionListProps {
  onSelect: (fertilizacion: any) => void;
  onNew: () => void;
}

export const FertilizacionList: React.FC<FertilizacionListProps> = ({ onSelect, onNew }) => {
  const { t } = useTranslation('cue');
  const [items, setItems] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [searchParcela, setSearchParcela] = useState('');
  const [showDeleted, setShowDeleted] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  const fetchItems = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const filters: Record<string, string> = {};
      if (searchParcela.trim()) filters.parcela_id = searchParcela.trim();
      if (showDeleted) filters.incluir_inactivos = 'true';
      const data = await fertilizacionesApi.list(filters);
      setItems(Array.isArray(data) ? data : data?.data || []);
    } catch (err: any) {
      setError(shownFailure(err, t('fertilisation.loadError'), 'fertilisations not loaded'));
    } finally {
      setLoading(false);
    }
  }, [searchParcela, showDeleted, refreshKey, t]);

  const handleRestore = (item: any) => {
    const id = item.id || item.orion_entity_id;
    fertilizacionesApi.restore(id)
      .then(() => setRefreshKey(k => k + 1))
      .catch((err: any) => alert(t('common.errorMessage', { message: err.error || t('common.restoreFailed') })));
  };

  useEffect(() => { fetchItems(); }, [fetchItems]);

  const formatDate = (d: string) => {
    if (!d) return '';
    try { return new Date(d).toLocaleDateString('es-ES'); } catch { return d; }
  };

  const tipoLabels: Record<string, string> = {
    mineral: t('fertilisation.typeMineral'),
    orgánico: t('fertilisation.typeOrganic'),
    estiércol: t('fertilisation.typeManure'),
    purín: t('fertilisation.typeSlurry'),
    compost: t('fertilisation.typeCompost'),
  };

  return React.createElement('div', { className: 'space-y-4' },
    // Search and action bar
    React.createElement('div', { className: 'flex gap-2 items-end flex-wrap' },
      React.createElement('div', { className: 'flex-1 min-w-[200px]' },
        React.createElement('label', { className: 'block text-sm font-medium text-nkz-text-secondary mb-1' }, t('common.filterByParcel')),
        React.createElement('div', { className: 'relative' },
          React.createElement(Search, { className: 'absolute left-2 top-2.5 h-4 w-4 text-nkz-text-muted' }),
          React.createElement('input', {
            type: 'text',
            className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded pl-8 pr-3 py-2 w-full',
            placeholder: t('common.parcelIdPlaceholder'),
            value: searchParcela,
            onChange: (e: React.ChangeEvent<HTMLInputElement>) => setSearchParcela(e.target.value),
          })
        )
      ),
      React.createElement('button', {
        className: 'bg-nkz-accent-base text-nkz-text-on-accent px-4 py-2 rounded hover:bg-nkz-accent-strong flex items-center gap-1 h-[38px]',
        onClick: onNew,
      },
        React.createElement(Plus, { className: 'h-4 w-4' }),
        React.createElement('span', null, t('fertilisation.new'))
      ),
      React.createElement('button', {
        onClick: () => setShowDeleted(!showDeleted),
        className: `px-3 py-1 text-xs rounded h-[38px] ${showDeleted ? 'bg-nkz-danger-soft text-nkz-danger-strong border border-nkz-danger/30' : 'bg-nkz-surface-sunken text-nkz-text-secondary border border-nkz-border'}`,
      }, showDeleted ? t('common.trash') : t('common.viewTrash'))
    ),

    // Content
    loading
      ? React.createElement('div', { className: 'flex justify-center py-8' },
          React.createElement(Loader2, { className: 'h-6 w-6 animate-spin text-nkz-success-strong' })
        )
      : error
        ? React.createElement('div', { className: 'bg-nkz-danger-soft border border-nkz-danger/30 rounded p-3 flex items-center gap-2' },
            React.createElement(AlertCircle, { className: 'h-5 w-5 text-nkz-danger-strong flex-shrink-0' }),
            React.createElement('span', { className: 'text-nkz-danger-strong text-sm' }, error)
          )
        : items.length === 0
          ? React.createElement('div', { className: 'text-center py-12 text-nkz-text-muted' },
              React.createElement('p', { className: 'text-sm' }, t('fertilisation.empty'))
            )
          : React.createElement('div', { className: 'space-y-2 max-h-[500px] overflow-y-auto' },
              items.map((item: any) => {
                const isInactive = item.isActive === false || item.is_active === false;
                return React.createElement('div', {
                  key: item.id || item.entityId,
                  className: `${isInactive ? 'bg-nkz-danger-soft border-nkz-danger/30' : 'bg-nkz-surface border-nkz-border'} rounded-lg shadow p-4 cursor-pointer hover:shadow-md transition-shadow border`,
                  onClick: () => onSelect(item),
                },
                  React.createElement('div', { className: 'flex justify-between items-start' },
                    React.createElement('h3', { className: 'font-semibold text-nkz-text-primary' },
                      tipoLabels[item.tipo] || item.tipo || t('fertilisation.untitled')
                    ),
                    isInactive
                      ? React.createElement('span', { className: 'text-xs text-nkz-danger-strong font-medium bg-nkz-danger-soft px-2 py-0.5 rounded' }, t('common.inactive'))
                      : item.fecha
                        ? React.createElement('span', { className: 'text-xs text-nkz-text-muted' }, formatDate(item.fecha))
                        : null
                  ),
                  React.createElement('div', { className: 'text-sm text-nkz-text-secondary mt-1' },
                    [item.parcela_id ? t('common.parcelLine', { parcel: item.parcela_id }) : null, item.dosis_kg_ha ? t('fertilisation.doseLine', { dose: item.dosis_kg_ha }) : null].filter(Boolean).join(' | ')
                  ),
                  (item.contenido_n_pct || item.contenido_p_pct)
                    ? React.createElement('div', { className: 'text-xs text-nkz-text-secondary mt-1' },
                        [item.contenido_n_pct ? `N: ${item.contenido_n_pct}%` : null, item.contenido_p_pct ? `P: ${item.contenido_p_pct}%` : null].filter(Boolean).join(' | ')
                      )
                    : null,
                  isInactive
                    ? React.createElement('button', {
                        onClick: (e: React.MouseEvent) => { e.stopPropagation(); handleRestore(item); },
                        className: 'text-xs text-nkz-success-strong underline mt-2',
                      }, t('registro.move.restore'))
                    : null
                );
              })
            )
  );
};
