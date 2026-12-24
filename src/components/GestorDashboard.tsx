import React, { useState, useEffect } from 'react';

interface GestorDashboardProps {
  onSelectSubmission?: (submission: any) => void;
  onManageFarm?: () => void;
}

export const GestorDashboard: React.FC<GestorDashboardProps> = ({ onSelectSubmission, onManageFarm }) => {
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
      .catch(err => { setError(err.message); setLoading(false); });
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
    return React.createElement('div', { className: 'p-4 text-center text-nkz-text-muted text-sm' }, 'Cargando envíos...');
  }

  // Error state
  if (error) {
    return React.createElement('div', { className: 'p-4' },
      React.createElement('div', { className: 'bg-nkz-danger-soft text-nkz-danger-strong p-3 rounded text-sm' }, 'Error: ' + error),
      React.createElement('button', {
        onClick: fetchSubmissions,
        className: 'mt-2 text-sm text-nkz-info-strong hover:underline'
      }, 'Reintentar')
    );
  }

  return React.createElement('div', { className: 'space-y-4' },
    // Header
    React.createElement('div', { className: 'flex items-center justify-between' },
      React.createElement('div', { className: 'flex items-center gap-3' },
        React.createElement('h3', { className: 'text-lg font-bold text-nkz-text-primary' }, 'Envíos a IUWS'),
        React.createElement('span', { className: 'text-sm text-nkz-text-muted' }, submissions.length + ' envíos')
      ),
      React.createElement('button', {
        onClick: function () { onManageFarm?.(); },
        className: 'px-3 py-1.5 text-xs bg-blue-600 text-white rounded hover:bg-blue-700 font-medium'
      }, 'Gestionar explotación')
    ),

    // Filters
    React.createElement('div', { className: 'flex gap-2' },
      React.createElement('select', {
        value: estadoFilter,
        onChange: (e) => setEstadoFilter(e.target.value),
        className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded px-2 py-1 text-xs'
      },
        React.createElement('option', { value: '' }, 'Todos los estados'),
        React.createElement('option', { value: 'pendiente' }, 'Pendiente'),
        React.createElement('option', { value: 'procesando' }, 'Procesando'),
        React.createElement('option', { value: 'firmado' }, 'Firmado'),
        React.createElement('option', { value: 'aceptado' }, 'Aceptado'),
        React.createElement('option', { value: 'rechazado_con_errores' }, 'Rechazado'),
        React.createElement('option', { value: 'borrador' }, 'Borrador'),
        React.createElement('option', { value: 'validado' }, 'Validado')
      ),
      React.createElement('button', {
        onClick: fetchSubmissions,
        className: 'px-3 py-1 text-xs bg-nkz-surface-sunken text-nkz-text-secondary rounded hover:text-nkz-text-primary'
      }, 'Actualizar')
    ),

    // Empty state
    !loading && submissions.length === 0 &&
      React.createElement('div', { className: 'p-4 text-center text-nkz-text-muted text-sm' },
        'No hay envíos registrados para sus explotaciones autorizadas'
      ),

    // Table
    submissions.length > 0 && React.createElement('div', { className: 'overflow-x-auto' },
      React.createElement('table', { className: 'w-full text-sm' },
        React.createElement('thead', null,
          React.createElement('tr', { className: 'border-b bg-nkz-surface-sunken' },
            React.createElement('th', { className: 'text-left p-2 font-medium text-nkz-text-secondary' }, 'Explotación'),
            React.createElement('th', { className: 'text-left p-2 font-medium text-nkz-text-secondary' }, 'Fecha'),
            React.createElement('th', { className: 'text-left p-2 font-medium text-nkz-text-secondary' }, 'Tipo'),
            React.createElement('th', { className: 'text-left p-2 font-medium text-nkz-text-secondary' }, 'Estado'),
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
                React.createElement('div', { className: 'font-medium' }, s.farmer_name || s.tenant_id || 'Sin nombre'),
                React.createElement('div', { className: 'text-xs text-nkz-text-muted' }, s.tenant_id)
              ),
              React.createElement('td', { className: 'p-2 text-xs' },
                s.fecha_presentacion ? new Date(s.fecha_presentacion).toLocaleDateString('es-ES') : (s.created_at ? new Date(s.created_at).toLocaleDateString('es-ES') : '—')
              ),
              React.createElement('td', { className: 'p-2 text-xs' }, s.payload_type || 'Alta'),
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
