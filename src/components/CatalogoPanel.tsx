import React, { useState, useEffect, useCallback } from 'react';
import { Search, Loader2, AlertCircle } from 'lucide-react';
import { useTranslation } from '@nekazari/sdk';
import { catalogosApi } from '../services/cueApi';
import { shownFailure } from '../lib/failure';

export const CatalogoPanel: React.FC = () => {
  const { t } = useTranslation('cue');
  // ROPO search
  const [ropoTerm, setRopoTerm] = useState('');
  const [ropoResults, setRopoResults] = useState<any[]>([]);
  const [ropoLoading, setRopoLoading] = useState(false);
  const [ropoError, setRopoError] = useState<string | null>(null);
  const [ropoSearched, setRopoSearched] = useState(false);

  // Fertilizer search
  const [fertTerm, setFertTerm] = useState('');
  const [fertResults, setFertResults] = useState<any[]>([]);
  const [fertLoading, setFertLoading] = useState(false);
  const [fertError, setFertError] = useState<string | null>(null);
  const [fertSearched, setFertSearched] = useState(false);

  const searchRopo = useCallback(async () => {
    if (!ropoTerm.trim()) return;
    setRopoLoading(true);
    setRopoError(null);
    setRopoSearched(true);
    try {
      const data = await catalogosApi.productosRopo({ nombre: ropoTerm.trim() });
      setRopoResults(Array.isArray(data) ? data : data?.data || []);
    } catch (err: any) {
      setRopoError(shownFailure(err, t('catalog.ropoSearchError'), 'product search failed'));
      setRopoResults([]);
    } finally {
      setRopoLoading(false);
    }
  }, [ropoTerm, t]);

  const searchFert = useCallback(async () => {
    if (!fertTerm.trim()) return;
    setFertLoading(true);
    setFertError(null);
    setFertSearched(true);
    try {
      const data = await catalogosApi.productosFertilizantes({ nombre: fertTerm.trim() });
      setFertResults(Array.isArray(data) ? data : data?.data || []);
    } catch (err: any) {
      setFertError(shownFailure(err, t('catalog.fertiliserSearchError'), 'fertiliser search failed'));
      setFertResults([]);
    } finally {
      setFertLoading(false);
    }
  }, [fertTerm, t]);

  // Auto-search on enter
  const handleRopoKeyDown = (e: React.KeyboardEvent) => { if (e.key === 'Enter') { e.preventDefault(); searchRopo(); } };
  const handleFertKeyDown = (e: React.KeyboardEvent) => { if (e.key === 'Enter') { e.preventDefault(); searchFert(); } };

  const renderRopoTable = () => {
    if (ropoLoading) {
      return React.createElement('div', { className: 'flex justify-center py-6' },
        React.createElement(Loader2, { className: 'h-5 w-5 animate-spin text-nkz-success-strong' })
      );
    }
    if (ropoError) {
      return React.createElement('div', { className: 'bg-nkz-danger-soft border border-nkz-danger/30 rounded p-3 flex items-center gap-2' },
        React.createElement(AlertCircle, { className: 'h-4 w-4 text-nkz-danger-strong flex-shrink-0' }),
        React.createElement('span', { className: 'text-nkz-danger-strong text-xs' }, ropoError)
      );
    }
    if (ropoSearched && ropoResults.length === 0) {
      return React.createElement('div', { className: 'text-center py-6 text-nkz-text-muted text-sm' }, t('catalog.noRopoProducts'));
    }
    if (ropoResults.length === 0) {
      return null;
    }
    return React.createElement('div', { className: 'overflow-x-auto' },
      React.createElement('table', { className: 'w-full text-sm' },
        React.createElement('thead', null,
          React.createElement('tr', { className: 'bg-nkz-surface-sunken' },
            React.createElement('th', { className: 'text-left px-3 py-2 font-medium text-nkz-text-secondary text-xs uppercase' }, t('notebook.colRegNo')),
            React.createElement('th', { className: 'text-left px-3 py-2 font-medium text-nkz-text-secondary text-xs uppercase' }, t('catalog.tradeName')),
            React.createElement('th', { className: 'text-left px-3 py-2 font-medium text-nkz-text-secondary text-xs uppercase' }, t('catalog.activeSubstance')),
            React.createElement('th', { className: 'text-left px-3 py-2 font-medium text-nkz-text-secondary text-xs uppercase' }, t('masters.status'))
          )
        ),
        React.createElement('tbody', null,
          ropoResults.map((prod: any, i: number) =>
            React.createElement('tr', {
              key: prod.numero_registro || prod.id || i,
              className: 'border-b border-nkz-border hover:bg-nkz-surface-sunken',
            },
              React.createElement('td', { className: 'px-3 py-2 font-mono text-xs' }, prod.numero_registro || '—'),
              React.createElement('td', { className: 'px-3 py-2' }, prod.nombre_comercial || prod.nombre || '—'),
              React.createElement('td', { className: 'px-3 py-2 text-nkz-text-muted' }, prod.sustancia_activa || '—'),
              React.createElement('td', { className: 'px-3 py-2' },
                React.createElement('span', {
                  className: 'inline-block px-2 py-0.5 rounded text-xs font-medium ' +
                    (prod.estado === 'Autorizado' ? 'bg-nkz-success-soft text-nkz-success-strong' :
                     prod.estado === 'Revocado' ? 'bg-nkz-danger-soft text-nkz-danger-strong' :
                     'bg-nkz-warning-soft text-nkz-warning-strong')
                }, prod.estado || '—')
              )
            )
          )
        )
      )
    );
  };

  const renderFertTable = () => {
    if (fertLoading) {
      return React.createElement('div', { className: 'flex justify-center py-6' },
        React.createElement(Loader2, { className: 'h-5 w-5 animate-spin text-nkz-success-strong' })
      );
    }
    if (fertError) {
      return React.createElement('div', { className: 'bg-nkz-danger-soft border border-nkz-danger/30 rounded p-3 flex items-center gap-2' },
        React.createElement(AlertCircle, { className: 'h-4 w-4 text-nkz-danger-strong flex-shrink-0' }),
        React.createElement('span', { className: 'text-nkz-danger-strong text-xs' }, fertError)
      );
    }
    if (fertSearched && fertResults.length === 0) {
      return React.createElement('div', { className: 'text-center py-6 text-nkz-text-muted text-sm' }, t('catalog.noFertilisers'));
    }
    if (fertResults.length === 0) {
      return null;
    }
    return React.createElement('div', { className: 'overflow-x-auto' },
      React.createElement('table', { className: 'w-full text-sm' },
        React.createElement('thead', null,
          React.createElement('tr', { className: 'bg-nkz-surface-sunken' },
            React.createElement('th', { className: 'text-left px-3 py-2 font-medium text-nkz-text-secondary text-xs uppercase' }, t('notebook.colRegNo')),
            React.createElement('th', { className: 'text-left px-3 py-2 font-medium text-nkz-text-secondary text-xs uppercase' }, t('catalog.tradeName')),
            React.createElement('th', { className: 'text-left px-3 py-2 font-medium text-nkz-text-secondary text-xs uppercase' }, 'NPK'),
            React.createElement('th', { className: 'text-left px-3 py-2 font-medium text-nkz-text-secondary text-xs uppercase' }, t('masters.status'))
          )
        ),
        React.createElement('tbody', null,
          fertResults.map((prod: any, i: number) =>
            React.createElement('tr', {
              key: prod.numero_registro || prod.id || i,
              className: 'border-b border-nkz-border hover:bg-nkz-surface-sunken',
            },
              React.createElement('td', { className: 'px-3 py-2 font-mono text-xs' }, prod.numero_registro || '—'),
              React.createElement('td', { className: 'px-3 py-2' }, prod.nombre_comercial || prod.nombre || '—'),
              React.createElement('td', { className: 'px-3 py-2 text-nkz-text-muted' }, prod.npk || prod.formulacion || '—'),
              React.createElement('td', { className: 'px-3 py-2' },
                React.createElement('span', {
                  className: 'inline-block px-2 py-0.5 rounded text-xs font-medium ' +
                    (prod.estado === 'Autorizado' ? 'bg-nkz-success-soft text-nkz-success-strong' :
                     prod.estado === 'Revocado' ? 'bg-nkz-danger-soft text-nkz-danger-strong' :
                     'bg-nkz-warning-soft text-nkz-warning-strong')
                }, prod.estado || '—')
              )
            )
          )
        )
      )
    );
  };

  return React.createElement('div', { className: 'space-y-6' },
    // Section 1: ROPO Products
    React.createElement('div', { className: 'bg-nkz-surface rounded-lg shadow p-4' },
      React.createElement('h3', { className: 'text-md font-semibold text-nkz-text-primary mb-3' }, t('catalog.ropoTitle')),
      React.createElement('div', { className: 'flex gap-2 mb-3' },
        React.createElement('div', { className: 'relative flex-1' },
          React.createElement(Search, { className: 'absolute left-2 top-2.5 h-4 w-4 text-nkz-text-muted' }),
          React.createElement('input', {
            type: 'text',
            className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded pl-8 pr-3 py-2 w-full',
            placeholder: t('catalog.ropoSearchPlaceholder'),
            value: ropoTerm,
            onChange: (e: React.ChangeEvent<HTMLInputElement>) => setRopoTerm(e.target.value),
            onKeyDown: handleRopoKeyDown,
          })
        ),
        React.createElement('button', {
          onClick: searchRopo,
          className: 'bg-nkz-accent-base text-nkz-text-on-accent px-4 py-2 rounded hover:bg-nkz-accent-strong text-sm',
        }, t('common.search'))
      ),
      renderRopoTable()
    ),

    // Section 2: Fertilizer Products
    React.createElement('div', { className: 'bg-nkz-surface rounded-lg shadow p-4' },
      React.createElement('h3', { className: 'text-md font-semibold text-nkz-text-primary mb-3' }, t('catalog.fertiliserTitle')),
      React.createElement('div', { className: 'flex gap-2 mb-3' },
        React.createElement('div', { className: 'relative flex-1' },
          React.createElement(Search, { className: 'absolute left-2 top-2.5 h-4 w-4 text-nkz-text-muted' }),
          React.createElement('input', {
            type: 'text',
            className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded pl-8 pr-3 py-2 w-full',
            placeholder: t('catalog.fertiliserSearchPlaceholder'),
            value: fertTerm,
            onChange: (e: React.ChangeEvent<HTMLInputElement>) => setFertTerm(e.target.value),
            onKeyDown: handleFertKeyDown,
          })
        ),
        React.createElement('button', {
          onClick: searchFert,
          className: 'bg-nkz-accent-base text-nkz-text-on-accent px-4 py-2 rounded hover:bg-nkz-accent-strong text-sm',
        }, t('common.search'))
      ),
      renderFertTable()
    )
  );
};
