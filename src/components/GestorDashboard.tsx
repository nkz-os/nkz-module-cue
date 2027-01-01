import React, { useState, useEffect } from 'react';
import { SUBMISSION_ENABLED } from '../lib/features';
import { useTranslation } from '@nekazari/sdk';
import { shownFailure } from '../lib/failure';

interface GestorDashboardProps {
  onSelectSubmission?: (submission: any) => void;
  onManageFarm?: () => void;
}

export const GestorDashboard: React.FC<GestorDashboardProps> = ({ onSelectSubmission, onManageFarm }) => {
  const { t } = useTranslation('cue');
  const [submissions, setSubmissions] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [estadoFilter, setEstadoFilter] = useState('');
  const [farmerFilter, setFarmerFilter] = useState('');

  const fetchSubmissions = () => {
    setLoading(true);
    setError(null);
    const params = new URLSearchParams();
    if (estadoFilter) params.set('estado', estadoFilter);
    if (farmerFilter) params.set('farmer_tenant', farmerFilter);

    const apiUrl = ((window as any).__ENV__?.VITE_API_URL || '').replace(/\/$/, '');
    const url = `${apiUrl}/api/cue/gestor/submissions?${params}`;
    fetch(url, { credentials: 'include' })
      .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(data => { setSubmissions(Array.isArray(data) ? data : []); setLoading(false); })
      .catch(err => { setError(shownFailure(err, t('manager.submissionsLoadError'), 'submissions not loaded')); setLoading(false); });
  };

  useEffect(() => { fetchSubmissions(); }, [estadoFilter, farmerFilter]);

  const getEstadoColor = (estado: string) => {
    switch (estado) {
      case 'aceptado': return 'bg-nkz-success-soft text-nkz-success-strong';
      case 'rechazado_con_errores': return 'bg-nkz-danger-soft text-nkz-danger-strong';
      case 'pendiente': return 'bg-nkz-warning-soft text-nkz-warning-strong';
      case 'procesando': return 'bg-nkz-info-soft text-nkz-info-strong';
      case 'firmado': return 'bg-nkz-info-soft text-nkz-info-strong';
      case 'borrador': case 'validado': return 'bg-nkz-surface-sunken text-nkz-text-secondary';
      default: return 'bg-nkz-surface-sunken text-nkz-text-secondary';
    }
  };

  // Loading state
  if (loading && submissions.length === 0) {
    return React.createElement('div', { className: 'p-4 text-center text-nkz-text-muted text-sm' }, t('manager.loadingSubmissions'));
  }

  // Error state
  if (error) {
    return React.createElement('div', { className: 'p-4' },
      React.createElement('div', { className: 'bg-nkz-danger-soft text-nkz-danger-strong p-3 rounded text-sm' }, error),
      React.createElement('button', {
        onClick: fetchSubmissions,
        className: 'mt-2 text-sm text-nkz-info-strong hover:underline'
      }, t('manager.retry'))
    );
  }

  return React.createElement('div', { className: 'space-y-4' },
    // Header
    React.createElement('div', { className: 'flex items-center justify-between' },
      React.createElement('div', { className: 'flex items-center gap-3' },
        React.createElement('h3', { className: 'text-lg font-bold text-nkz-text-primary' }, t('manager.submissionsTitle')),
        React.createElement('span', { className: 'text-sm text-nkz-text-muted' }, t('manager.submissionCount', { n: submissions.length }))
      ),
      React.createElement('button', {
        onClick: function () { onManageFarm?.(); },
        className: 'px-3 py-1.5 text-xs bg-blue-600 text-white rounded hover:bg-blue-700 font-medium'
      }, t('manager.manageFarm'))
    ),

    // Filters
    React.createElement('div', { className: 'flex gap-2' },
      React.createElement('select', {
        value: estadoFilter,
        onChange: (e) => setEstadoFilter(e.target.value),
        className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded px-2 py-1 text-xs'
      },
        React.createElement('option', { value: '' }, t('manager.allStates')),
        React.createElement('option', { value: 'pendiente' }, t('manager.statePending')),
        React.createElement('option', { value: 'procesando' }, t('manager.stateProcessing')),
        React.createElement('option', { value: 'firmado' }, t('manager.stateSigned')),
        React.createElement('option', { value: 'aceptado' }, t('manager.stateAccepted')),
        React.createElement('option', { value: 'rechazado_con_errores' }, t('manager.stateRejected')),
        React.createElement('option', { value: 'borrador' }, t('manager.stateDraft')),
        React.createElement('option', { value: 'validado' }, t('manager.stateValidated'))
      ),
      React.createElement('button', {
        onClick: fetchSubmissions,
        className: 'px-3 py-1 text-xs bg-nkz-surface-sunken text-nkz-text-secondary rounded hover:text-nkz-text-primary'
      }, t('notebook.refresh'))
    ),

    // Empty state
    !loading && submissions.length === 0 &&
      React.createElement('div', { className: 'p-4 text-center text-nkz-text-muted text-sm' },
        t('manager.noSubmissions'),
        // While sending is off there can be none: said, so the empty list does not look like a fault.
        !SUBMISSION_ENABLED && React.createElement('span', { className: 'block mt-1' }, t('submit.unavailable'))
      ),

    // Table
    submissions.length > 0 && React.createElement('div', { className: 'overflow-x-auto' },
      React.createElement('table', { className: 'w-full text-sm' },
        React.createElement('thead', null,
          React.createElement('tr', { className: 'border-b bg-nkz-surface-sunken' },
            React.createElement('th', { className: 'text-left p-2 font-medium text-nkz-text-secondary' }, t('farm.sectionFarm')),
            React.createElement('th', { className: 'text-left p-2 font-medium text-nkz-text-secondary' }, t('notebook.colDate')),
            React.createElement('th', { className: 'text-left p-2 font-medium text-nkz-text-secondary' }, t('notebook.colType')),
            React.createElement('th', { className: 'text-left p-2 font-medium text-nkz-text-secondary' }, t('masters.status')),
            React.createElement('th', { className: 'text-left p-2 font-medium text-nkz-text-secondary' }, 'Ticket')
          )
        ),
        React.createElement('tbody', null,
          submissions.map(function (s: any, i: number) {
            return React.createElement('tr', {
              key: s.id || i,
              className: 'border-b hover:bg-nkz-surface-sunken cursor-pointer',
              onClick: function () { onSelectSubmission?.(s); }
            },
              React.createElement('td', { className: 'p-2' },
                React.createElement('div', { className: 'font-medium' }, s.farmer_name || s.tenant_id || t('common.unnamed')),
                React.createElement('div', { className: 'text-xs text-nkz-text-muted' }, s.tenant_id)
              ),
              React.createElement('td', { className: 'p-2 text-xs' },
                s.fecha_presentacion ? new Date(s.fecha_presentacion).toLocaleDateString('es-ES') : (s.created_at ? new Date(s.created_at).toLocaleDateString('es-ES') : '—')
              ),
              React.createElement('td', { className: 'p-2 text-xs' }, s.payload_type || t('manager.defaultSubmissionType')),
              React.createElement('td', { className: 'p-2' },
                React.createElement('span', { className: 'px-2 py-0.5 rounded-full text-xs font-medium ' + getEstadoColor(s.estado) }, s.estado)
              ),
              React.createElement('td', { className: 'p-2 text-xs font-mono' }, s.id_ticket || '—')
            );
          })
        )
      )
    )
  );
};
