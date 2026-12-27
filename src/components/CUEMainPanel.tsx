import React, { useState, useEffect, useCallback } from 'react';
import { useTranslation } from '@nekazari/sdk';
import { SlotShell } from '@nekazari/viewer-kit';
import { Loader2, AlertCircle, Plus, Search } from 'lucide-react';
import { CuadernoCampanyaPanel } from './CuadernoCampanyaPanel';
import { RegistroFitosanitarioPanel } from './RegistroFitosanitarioPanel';
import type { DirectForm } from '../lib/registro';
import { MaestrosPanel } from './MaestrosPanel';
import { ExplotacionList } from './ExplotacionList';
import { ExplotacionForm } from './ExplotacionForm';
import { CatalogoPanel } from './CatalogoPanel';
import { RecintoForm } from './RecintoForm';
import { RecintoBatchForm } from './RecintoBatchForm';
import { recintosApi, declaracionesApi, explotacionesApi, firmaApi, submissionsApi, catalogosApi, setGestorTargetTenant, autorizacionesApi, gestorApi } from '../services/cueApi';
import { FirmaWidget } from './FirmaWidget';
import { GestorDashboard } from './GestorDashboard';
import { GestorFarmSelector } from './GestorFarmSelector';

type TabId = 'cuaderno' | 'registro' | 'maestros' | 'explotaciones' | 'catalogos' | 'recintos' | 'comunidades' | 'gestoria';
type ViewMode = 'list' | 'create' | 'edit';

const cueAccent = { base: '#0891B2', soft: '#CFFAFE', strong: '#155E75' };

export const CUEMainPanel: React.FC = () => {
  const { t } = useTranslation('cue');
  const [activeTab, setActiveTab] = useState<TabId>('cuaderno');
  const [selectedEntity, setSelectedEntity] = useState<any>(null);
  // Kept here so that going to the masters and back loses nothing typed.
  const [directForm, setDirectForm] = useState<DirectForm | null>(null);
  const [mode, setMode] = useState<ViewMode>('list');
  const [farmsForSubmit, setFarmsForSubmit] = useState<any[]>([]);

  const TABS: { id: TabId; label: string }[] = [
    { id: 'cuaderno', label: t('nav.cuaderno') },
    { id: 'registro', label: t('nav.registro') },
    { id: 'maestros', label: t('nav.maestros') },
    { id: 'explotaciones', label: t('nav.explotaciones') },
    { id: 'catalogos', label: t('nav.catalogos') },
    { id: 'recintos', label: t('nav.recintos') },
    { id: 'comunidades', label: t('nav.comunidades') },
    { id: 'gestoria', label: t('nav.gestoria') },
  ];

  // Recintos tab state
  const [batchRecintos, setBatchRecintos] = useState(false);

  // Comunidades tab state
  const [endpoints, setEndpoints] = useState<any[]>([]);
  const [loadingEndpoints, setLoadingEndpoints] = useState(false);

  const [declarationId, setDeclarationId] = useState('');
  const [recintoList, setRecintoList] = useState<any[]>([]);
  const [recintoListLoading, setRecintoListLoading] = useState(false);
  const [recintoListError, setRecintoListError] = useState<string | null>(null);
  const [selectedRecinto, setSelectedRecinto] = useState<any>(null);
  const [recintoMode, setRecintoMode] = useState<'list' | 'create' | 'edit'>('list');

  // Firma / submit state
  const [certB64, setCertB64] = useState<string | null>(null);
  const [certPassword, setCertPassword] = useState<string | null>(null);
  const [firmaLoaded, setFirmaLoaded] = useState(false);
  const [submitFarmId, setSubmitFarmId] = useState('');
  const [submitLoading, setSubmitLoading] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitResult, setSubmitResult] = useState<any>(null);

  // Gestor mode state
  const [isGestor, setIsGestor] = useState(false);
  const [gestorTargetTenant, setGestorTargetTenantState] = useState<string | null>(null);
  const [gestorTargetFarmName, setGestorTargetFarmName] = useState<string | null>(null);
  const [gestorView, setGestorView] = useState<'dashboard' | 'farm'>('dashboard');

  // Gestoria tab state (farmer side — authorization management)
  const [autorizaciones, setAutorizaciones] = useState<any[]>([]);
  const [loadingAuth, setLoadingAuth] = useState(false);
  const [gestorEmail, setGestorEmail] = useState('');
  const [authorizing, setAuthorizing] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);

  // Gestor-side: solicitar acceso state
  const [solicitarEmail, setSolicitarEmail] = useState('');
  const [solicitandoAcceso, setSolicitandoAcceso] = useState(false);
  const [solicitudResult, setSolicitudResult] = useState<string | null>(null);

  const handleSelect = (entity: any) => {
    setSelectedEntity(entity);
    setMode('edit');
  };

  const handleNew = () => {
    setSelectedEntity(null);
    setMode('create');
  };

  const handleSaved = () => {
    setSelectedEntity(null);
    setMode('list');
  };

  const handleTabChange = (tabId: TabId) => {
    setActiveTab(tabId);
    setSelectedEntity(null);
    setMode('list');
    // Reset recintos tab state
    if (tabId !== 'recintos') {
      setRecintoMode('list');
      setSelectedRecinto(null);
    }
  };

  const dispatchRecintosUpdated = useCallback(function (list: any[], selected: string | null = null) {
    window.dispatchEvent(new CustomEvent('cue:recintos-updated', {
      detail: { enclosures: list, selectedId: selected },
    }));
  }, []);

  const dispatchRecintosCleared = useCallback(function () {
    window.dispatchEvent(new CustomEvent('cue:recintos-cleared'));
  }, []);

  // Fetch recintos when declarationId changes
  const fetchRecintos = useCallback(function () {
    if (!declarationId.trim()) {
      setRecintoList([]);
      dispatchRecintosCleared();
      return;
    }
    setRecintoListLoading(true);
    setRecintoListError(null);
    recintosApi.listByDeclaracion(declarationId.trim())
      .then(function (data: any) {
        var list = Array.isArray(data) ? data : (data?.data || []);
        setRecintoList(list);
        dispatchRecintosUpdated(list);
        setRecintoListLoading(false);
      })
      .catch(function (err: any) {
        setRecintoListError(err?.error || err?.message || 'Error al cargar recintos');
        dispatchRecintosCleared();
        setRecintoListLoading(false);
      });
  }, [declarationId, dispatchRecintosCleared, dispatchRecintosUpdated]);

  useEffect(function () {
    if (activeTab === 'recintos' && declarationId.trim()) {
      fetchRecintos();
    }
  }, [activeTab, declarationId, fetchRecintos]);

  // Fetch endpoints when Comunidades tab is selected
  useEffect(function () {
    if (activeTab === 'comunidades') {
      setLoadingEndpoints(true);
      catalogosApi.endpointsAutonomicos()
        .then((data: any) => setEndpoints(Array.isArray(data) ? data : []))
        .catch(() => setEndpoints([]))
        .finally(() => setLoadingEndpoints(false));
    }
  }, [activeTab]);

  // Gestor detection: check roles on mount
  useEffect(() => {
    const ctx = (window as any).__nekazariAuthContext;
    const roles = ctx?.roles || [];
    if (roles.includes('GestorCUE')) {
      setIsGestor(true);
      setGestorTargetTenant(null); // reset module-level gestor state
    }
  }, []);

  // Load farms for the IUWS submission dropdown
  useEffect(() => {
    explotacionesApi.list()
      .then((data: any) => setFarmsForSubmit(Array.isArray(data) ? data : []))
      .catch(() => setFarmsForSubmit([]));
  }, [gestorTargetTenant]);

  // Fetch autorizaciones when Gestoria tab is active (farmer side)
  useEffect(() => {
    if (activeTab === 'gestoria') {
      setLoadingAuth(true);
      autorizacionesApi.list()
        .then(data => { setAutorizaciones(Array.isArray(data) ? data : []); setLoadingAuth(false); })
        .catch(() => setLoadingAuth(false));
    }
  }, [activeTab]);

  const handleRecintoNew = function () {
    setSelectedRecinto(null);
    setRecintoMode('create');
  };

  const handleRecintoSelect = function (recinto: any) {
    const id = recinto.id || recinto.orion_entity_id || null;
    window.dispatchEvent(new CustomEvent('cue:recinto-selected', {
      detail: { selectedId: id },
    }));
    setSelectedRecinto(recinto);
    setRecintoMode('edit');
  };

  const handleRecintoSaved = function () {
    setSelectedRecinto(null);
    setRecintoMode('list');
    fetchRecintos();
  };

  const handleDuplicarDeclaracion = function (declId: string) {
    const nuevaCampanya = prompt('Nueva campaña (año):', String(new Date().getFullYear()));
    if (!nuevaCampanya) return;
    declaracionesApi.duplicar(declId, parseInt(nuevaCampanya))
      .then(() => alert('Declaración duplicada correctamente'))
      .catch(err => alert('Error: ' + (err.error || 'No se pudo duplicar')));
  };

  // Firma handlers (cert kept in browser memory and sent atomically with POST /submit)
  const handleCertLoaded = async function (b64: string, password: string) {
    setCertB64(b64);
    setCertPassword(password);
    setFirmaLoaded(Boolean(b64 && password));
  };

  const handleCertClear = function () {
    setCertB64(null);
    setCertPassword(null);
    setFirmaLoaded(false);
    firmaApi.purgeCert().catch(function () {});
  };

  const handleSubmit = async function () {
    if (!submitFarmId.trim()) return;
    setSubmitLoading(true);
    setSubmitError(null);
    setSubmitResult(null);
    try {
      const payload: Record<string, any> = {};
      if (certB64 && certPassword) {
        payload.certificado = certB64;
        payload.contrasena = certPassword;
      }
      const result = await submissionsApi.submit(submitFarmId.trim(), payload);
      setSubmitResult(result);
    } catch (err: any) {
      setSubmitError(err?.error || 'Error al enviar a IUWS');
    } finally {
      // Always wipe certificate material from frontend state after submission attempt
      setFirmaLoaded(false);
      setCertB64(null);
      setCertPassword(null);
      setSubmitLoading(false);
    }
  };

  const renderRecintosTab = function () {
    if (recintoMode === 'create' || recintoMode === 'edit') {
      if (!declarationId.trim()) {
        return React.createElement('div', { className: 'p-4 text-center text-nkz-text-muted text-sm' },
          'Seleccione una declaración primero'
        );
      }
      return React.createElement(RecintoForm, {
        key: selectedRecinto?.id || 'new',
        declaracionId: declarationId.trim(),
        onSaved: handleRecintoSaved,
        recinto: recintoMode === 'edit' ? selectedRecinto : undefined,
      });
    }

    return React.createElement('div', { className: 'space-y-4' },
      // Declaration ID input
      React.createElement('div', null,
        React.createElement('label', { className: 'block text-sm font-medium text-nkz-text-secondary mb-1' },
          'ID de Declaración'
        ),
        React.createElement('div', { className: 'flex gap-2' },
          React.createElement('input', {
            type: 'text',
            value: declarationId,
            onChange: function (e: React.ChangeEvent<HTMLInputElement>) {
              const nextId = e.target.value;
              setDeclarationId(nextId);
              if (!nextId.trim()) {
                dispatchRecintosCleared();
              }
            },
            placeholder: 'UUID de la declaración...',
            className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded px-3 py-2 w-full text-sm flex-1',
          }),
          React.createElement('button', {
            onClick: fetchRecintos,
            disabled: !declarationId.trim() || recintoListLoading,
            className: 'px-3 py-2 bg-nkz-accent-base text-nkz-text-on-accent rounded hover:bg-nkz-accent-strong text-sm flex items-center gap-1 disabled:opacity-50',
          },
            React.createElement(Search, { className: 'h-4 w-4' }),
            'Buscar'
          ),
          declarationId.trim()
            ? React.createElement('button', {
                onClick: function () { handleDuplicarDeclaracion(declarationId.trim()); },
                disabled: recintoListLoading,
                className: 'px-3 py-2 bg-blue-600 text-white rounded hover:bg-blue-700 text-sm flex items-center gap-1 disabled:opacity-50',
              }, 'Duplicar campaña')
            : null
        )
      ),

      // Content area
      !declarationId.trim()
        ? React.createElement('div', { className: 'text-center py-12 text-nkz-text-muted' },
            React.createElement('p', { className: 'text-sm' }, 'Seleccione una línea de declaración primero')
          )
        : batchRecintos
          ? React.createElement(RecintoBatchForm, {
              key: 'batch',
              declaracionId: declarationId.trim(),
              onSaved: fetchRecintos,
            })
          : recintoListLoading
          ? React.createElement('div', { className: 'flex justify-center py-8' },
              React.createElement(Loader2, { className: 'h-6 w-6 animate-spin text-nkz-success-strong' })
            )
          : recintoListError
            ? React.createElement('div', { className: 'bg-nkz-danger-soft border border-nkz-danger/30 rounded p-3 flex items-center gap-2' },
                React.createElement(AlertCircle, { className: 'h-5 w-5 text-nkz-danger-strong flex-shrink-0' }),
                React.createElement('span', { className: 'text-nkz-danger-strong text-sm' }, recintoListError)
              )
            : recintoList.length === 0
              ? React.createElement('div', { className: 'text-center py-12 text-nkz-text-muted' },
                  React.createElement('p', { className: 'text-sm' }, 'No hay recintos para esta declaración')
                )
              : React.createElement('div', { className: 'space-y-2' },
                  React.createElement('div', { className: 'flex items-center justify-between' },
                    React.createElement('span', { className: 'text-sm font-medium text-nkz-text-secondary' },
                      recintoList.length + ' recinto(s)'
                    ),
                    React.createElement('div', { className: 'flex items-center gap-2' },
                    React.createElement('button', {
                      onClick: handleRecintoNew,
                      className: 'bg-nkz-accent-base text-nkz-text-on-accent px-3 py-1.5 rounded text-sm hover:bg-nkz-accent-strong flex items-center gap-1',
                    },
                      React.createElement(Plus, { className: 'h-3.5 w-3.5' }),
                      'Nuevo'
                    ),
                    React.createElement('button', {
                      onClick: () => setBatchRecintos(!batchRecintos),
                      className: 'px-3 py-1.5 text-xs rounded ' + (batchRecintos ? 'bg-blue-600 text-white' : 'bg-nkz-surface-sunken text-nkz-text-secondary'),
                    }, batchRecintos ? 'Individual' : 'Crear en lote')
                  )
                  ),
                  React.createElement('div', { className: 'space-y-1 max-h-[400px] overflow-y-auto' },
                    recintoList.map(function (recinto: any, i: number) {
                      return React.createElement('div', {
                        key: recinto.id || recinto.orion_entity_id || i,
                        className: 'bg-nkz-surface rounded-lg shadow p-3 cursor-pointer hover:shadow-md transition-shadow border border-nkz-border',
                        onClick: function () { handleRecintoSelect(recinto); },
                      },
                        React.createElement('div', { className: 'flex items-center justify-between' },
                          React.createElement('div', null,
                            React.createElement('h4', { className: 'font-medium text-nkz-text-primary text-sm' },
                              recinto.sigpacReference || recinto.referencia_sigpac || 'Recinto ' + (i + 1)
                            ),
                            React.createElement('div', { className: 'text-xs text-nkz-text-muted mt-0.5' },
                              recinto.area_ha != null
                                ? recinto.area_ha.toFixed(2) + ' ha'
                                : recinto.superficie_admisible_ha != null
                                  ? recinto.superficie_admisible_ha.toFixed(2) + ' ha admisibles'
                                  : 'Sin superficie'
                            )
                          ),
                          recinto.geometria || recinto.geometry
                            ? React.createElement('span', { className: 'text-xs bg-nkz-info-soft text-nkz-info-strong px-2 py-0.5 rounded' }, 'MAP')
                            : null
                        )
                      );
                    })
                  )
                )
    );
  };

  const renderTabContent = () => {
    // If in create or edit mode, show the form for explotaciones
    if (mode !== 'list' && activeTab === 'explotaciones') {
      return React.createElement(ExplotacionForm, {
        key: selectedEntity?.id || 'new',
        onSaved: handleSaved,
        explotacion: mode === 'edit' ? selectedEntity : undefined,
      });
    }

    // Main views
    switch (activeTab) {
      case 'cuaderno':
        return React.createElement(CuadernoCampanyaPanel, null);
      case 'registro':
        return React.createElement(RegistroFitosanitarioPanel, {
          draft: { form: directForm, setForm: setDirectForm, openMasters: () => setActiveTab('maestros') },
        });
      case 'maestros':
        return React.createElement(MaestrosPanel, null);
      case 'explotaciones':
        return React.createElement(ExplotacionList, {
          key: 'list',
          onSelect: handleSelect,
          onNew: handleNew,
        });
      case 'catalogos':
        return React.createElement(CatalogoPanel, null);
      case 'recintos':
        return renderRecintosTab();
      case 'gestoria':
        return React.createElement('div', { className: 'space-y-4' },
          React.createElement('h3', { className: 'text-lg font-bold text-nkz-text-primary' }, 'Gestoría — Autorizaciones'),

          React.createElement('p', { className: 'text-sm text-nkz-text-muted' },
            'Autorice a una gestoría para que pueda gestionar su cuaderno de campo y realizar envíos al IUWS en su nombre. '
            + 'Solo un gestor puede estar autorizado a la vez.'
          ),

          // ── Existing authorizations ──
          loadingAuth && React.createElement('div', { className: 'text-nkz-text-muted text-sm' }, 'Cargando...'),

          !loadingAuth && autorizaciones.length === 0 &&
            React.createElement('div', { className: 'text-nkz-text-muted text-sm py-4 text-center bg-nkz-surface-sunken rounded border' },
              'No hay gestores autorizados ni solicitudes pendientes.'
            ),

          autorizaciones.map(function (a: any) {
            const isPending = !a.autorizado;
            const isActive = a.autorizado;
            return React.createElement('div', {
              key: a.id,
              className: 'flex items-center justify-between bg-nkz-surface border rounded-lg p-4 ' +
                (isPending ? 'border-nkz-warning/30 bg-nkz-warning-soft' : 'border-nkz-success/30')
            },
              React.createElement('div', { className: 'flex-1' },
                React.createElement('div', { className: 'flex items-center gap-2' },
                  React.createElement('span', { className: 'font-medium text-sm' }, a.gestor_username),
                  isActive && React.createElement('span', {
                    className: 'px-2 py-0.5 rounded-full text-xs font-medium bg-nkz-success-soft text-nkz-success-strong'
                  }, 'Activo'),
                  isPending && React.createElement('span', {
                    className: 'px-2 py-0.5 rounded-full text-xs font-medium bg-nkz-warning-soft text-nkz-warning-strong'
                  }, 'Pendiente de aprobación')
                ),
                React.createElement('div', { className: 'text-xs text-nkz-text-secondary mt-1' },
                  'Autorizado el ' + (a.autorizado_at
                    ? new Date(a.autorizado_at).toLocaleDateString('es-ES')
                    : new Date(a.created_at).toLocaleDateString('es-ES'))
                )
              ),
              React.createElement('div', { className: 'flex items-center gap-2' },
                isPending && React.createElement('button', {
                  onClick: function () {
                    if (!window.confirm(
                      '¿Autorizar a ' + a.gestor_username + ' para gestionar su cuaderno de campo?\n\n'
                      + 'Podrá ver y modificar todos sus datos, y realizar envíos al IUWS en su nombre.'
                    )) return;
                    autorizacionesApi.aprobar(a.id)
                      .then(function () {
                        setAutorizaciones(function (prev: any[]) {
                          return prev.map(function (x: any) { return x.id === a.id ? { ...x, autorizado: true } : x; });
                        });
                      })
                      .catch(function (err: any) { alert(err.error || 'Error al aprobar'); });
                  },
                  className: 'px-3 py-1 text-xs bg-nkz-accent-base text-nkz-text-on-accent rounded hover:bg-nkz-accent-strong font-medium'
                }, 'Aprobar'),
                isPending && React.createElement('button', {
                  onClick: function () {
                    if (!window.confirm('¿Rechazar la solicitud de ' + a.gestor_username + '?')) return;
                    autorizacionesApi.rechazar(a.id)
                      .then(function () {
                        setAutorizaciones(function (prev: any[]) { return prev.filter(function (x: any) { return x.id !== a.id; }); });
                      })
                      .catch(function (err: any) { alert(err.error || 'Error al rechazar'); });
                  },
                  className: 'px-3 py-1 text-xs bg-nkz-surface-sunken text-nkz-text-secondary rounded hover:text-nkz-text-primary'
                }, 'Rechazar'),
                isActive && React.createElement('button', {
                  onClick: function () {
                    if (!window.confirm(
                      '¿Revocar el acceso de ' + a.gestor_username + '?\n\n'
                      + 'Dejará de poder acceder a su cuaderno de campo inmediatamente.'
                    )) return;
                    autorizacionesApi.revocar(a.id)
                      .then(function () {
                        setAutorizaciones(function (prev: any[]) {
                          return prev.map(function (x: any) { return x.id === a.id ? { ...x, autorizado: false } : x; });
                        });
                      })
                      .catch(function (err: any) { alert(err.error || 'Error al revocar'); });
                  },
                  className: 'px-3 py-1 text-xs bg-nkz-danger-soft text-nkz-danger-strong rounded hover:bg-nkz-danger-soft font-medium'
                }, 'Revocar acceso')
              )
            );
          }),

          // ── Authorize new gestor form (Fix #1: single email field) ──
          React.createElement('div', { className: 'bg-nkz-info-soft border border-nkz-info/30 rounded-lg p-4 mt-4' },
            React.createElement('h4', { className: 'text-sm font-medium text-nkz-info-strong mb-2' }, 'Autorizar a una gestoría'),
            React.createElement('p', { className: 'text-xs text-nkz-info-strong mb-3' },
              'Introduzca el email del gestor. El sistema verificará que tiene el rol GestorCUE y lo autorizará automáticamente.'
            ),
            authError && React.createElement('div', { className: 'mb-3 bg-nkz-danger-soft border border-nkz-danger/30 rounded p-2 text-xs text-nkz-danger-strong' }, authError),
            React.createElement('div', { className: 'flex gap-2' },
              React.createElement('input', {
                type: 'email',
                value: gestorEmail,
                onChange: function (e) { setGestorEmail(e.target.value); setAuthError(null); },
                onKeyDown: function (e) { if (e.key === 'Enter') { e.preventDefault(); } },
                placeholder: 'email@example.com',
                className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-info/30 rounded px-3 py-2 flex-1 text-sm'
              }),
              React.createElement('button', {
                onClick: function () {
                  var email = gestorEmail.trim();
                  if (!email) { setAuthError('Introduzca un email'); return; }
                  if (!window.confirm(
                    '¿Autorizar a ' + email + ' para gestionar su cuaderno de campo?\n\n'
                    + 'Esta persona/empresa podrá:\n'
                    + '• Ver y modificar todos sus datos de explotación\n'
                    + '• Gestionar tratamientos, fertilizaciones y recintos\n'
                    + '• Realizar envíos oficiales al IUWS en su nombre\n\n'
                    + 'Puede revocar este acceso en cualquier momento.'
                  )) return;
                  setAuthorizing(true);
                  setAuthError(null);
                  autorizacionesApi.solicitar(email)
                    .then(function (data: any) {
                      setGestorEmail('');
                      setAuthorizing(false);
                      // Refresh list
                      autorizacionesApi.list()
                        .then(function (d: any) { setAutorizaciones(Array.isArray(d) ? d : []); });
                    })
                    .catch(function (err: any) {
                      setAuthError(err.error || 'Error al autorizar');
                      setAuthorizing(false);
                    });
                },
                disabled: !gestorEmail.trim() || authorizing,
                className: 'px-4 py-2 text-sm rounded text-white font-medium whitespace-nowrap ' +
                  (!gestorEmail.trim() || authorizing ? 'bg-gray-300 cursor-not-allowed' : 'bg-blue-600 hover:bg-blue-700')
              }, authorizing ? 'Autorizando...' : 'Autorizar gestor')
            )
          )
        );
      case 'comunidades':
        return React.createElement('div', { className: 'space-y-4' },
          React.createElement('h3', { className: 'text-lg font-bold' }, 'Endpoints IUWS por Comunidad Autónoma'),

          loadingEndpoints && React.createElement('div', { className: 'text-nkz-text-muted text-sm' }, 'Cargando...'),

          !loadingEndpoints && endpoints.length === 0 &&
            React.createElement('div', { className: 'text-nkz-text-muted text-sm' }, 'No hay endpoints configurados'),

          !loadingEndpoints && endpoints.length > 0 &&
            React.createElement('div', { className: 'overflow-x-auto' },
              React.createElement('table', { className: 'w-full text-sm' },
                React.createElement('thead', null,
                  React.createElement('tr', { className: 'border-b' },
                    React.createElement('th', { className: 'text-left p-2' }, 'Provincia'),
                    React.createElement('th', { className: 'text-left p-2' }, 'Comunidad'),
                    React.createElement('th', { className: 'text-left p-2' }, 'URL IUWS'),
                    React.createElement('th', { className: 'text-left p-2' }, 'Sandbox'),
                    React.createElement('th', { className: 'text-center p-2' }, 'Activo')
                  )
                ),
                React.createElement('tbody', null,
                  endpoints.map(function (ep: any) {
                    return React.createElement('tr', { key: ep.codigo_provincia, className: 'border-b hover:bg-nkz-surface-sunken' },
                      React.createElement('td', { className: 'p-2 font-mono' }, ep.codigo_provincia),
                      React.createElement('td', { className: 'p-2' }, ep.comunidad),
                      React.createElement('td', { className: 'p-2 text-xs font-mono truncate max-w-[200px]' }, ep.iuws_base_url),
                      React.createElement('td', { className: 'p-2 text-xs text-nkz-text-muted' }, ep.sandbox_url || '—'),
                      React.createElement('td', { className: 'p-2 text-center' },
                        ep.activo
                          ? React.createElement('span', { className: 'text-nkz-success-strong' }, '✓')
                          : React.createElement('span', { className: 'text-nkz-danger-strong' }, '—')
                      )
                    );
                  })
                )
              )
            ),

          React.createElement('div', { className: 'bg-nkz-info-soft text-nkz-info-strong p-3 rounded text-xs' },
            'Los endpoints IUWS son específicos de cada comunidad autónoma. Se resuelven automáticamente a partir del código provincial del REGEPA de la explotación.'
          )
        );
      default:
        return null;
    }
  };

  // Gestor: show consolidated dashboard
  if (isGestor && gestorView === 'dashboard') {
    return React.createElement('div', { className: 'space-y-4' },
      // "Solicitar acceso" section (Fix #5)
      React.createElement('div', { className: 'bg-nkz-surface border rounded-lg p-4' },
        React.createElement('h4', { className: 'text-sm font-medium text-nkz-text-secondary mb-2' }, 'Solicitar acceso a nueva explotación'),
        React.createElement('p', { className: 'text-xs text-nkz-text-muted mb-3' },
          'Introduzca el email del agricultor para solicitar acceso a su cuaderno de campo. El agricultor deberá aprobar la solicitud desde su pestaña Gestoría.'
        ),
        solicitudResult && React.createElement('div', { className: 'mb-3 bg-nkz-success-soft border border-nkz-success/30 rounded p-2 text-xs text-nkz-success-strong' }, solicitudResult),
        React.createElement('div', { className: 'flex gap-2' },
          React.createElement('input', {
            type: 'email',
            value: solicitarEmail,
            onChange: function (e) { setSolicitarEmail(e.target.value); setSolicitudResult(null); },
            onKeyDown: function (e) { if (e.key === 'Enter') { e.preventDefault(); } },
            placeholder: 'email@example.com',
            className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded px-3 py-2 flex-1 text-sm'
          }),
          React.createElement('button', {
            onClick: function () {
              var email = solicitarEmail.trim();
              if (!email) return;
              setSolicitandoAcceso(true);
              setSolicitudResult(null);
              gestorApi.solicitarAcceso(email)
                .then(function (data: any) {
                  setSolicitarEmail('');
                  setSolicitudResult(data.message || 'Solicitud enviada correctamente');
                  setSolicitandoAcceso(false);
                })
                .catch(function (err: any) {
                  setSolicitudResult(err.error || 'Error al solicitar acceso');
                  setSolicitandoAcceso(false);
                });
            },
            disabled: !solicitarEmail.trim() || solicitandoAcceso,
            className: 'px-4 py-2 text-sm rounded text-white font-medium whitespace-nowrap ' +
              (!solicitarEmail.trim() || solicitandoAcceso ? 'bg-gray-300 cursor-not-allowed' : 'bg-indigo-600 hover:bg-indigo-700')
          }, solicitandoAcceso ? 'Solicitando...' : 'Solicitar acceso')
        )
      ),
      React.createElement(GestorDashboard, {
        onSelectSubmission: function (sub: any) {
          setGestorTargetTenantState(sub.tenant_id);
          setGestorTargetFarmName(sub.farmer_name || sub.tenant_id);
          setGestorTargetTenant(sub.tenant_id);
          setGestorView('farm');
        },
        onManageFarm: function () {
          setGestorView('farm');
        }
      })
    );
  }

  // Gestor: show farm selector before entering a specific farm
  if (isGestor && gestorView === 'farm' && !gestorTargetTenant) {
    return React.createElement('div', { className: 'space-y-4' },
      React.createElement('button', {
        onClick: function () { setGestorView('dashboard'); },
        className: 'text-sm text-nkz-info-strong hover:underline'
      }, '← Volver al dashboard'),
      React.createElement(GestorFarmSelector, {
        onSelectFarm: function (tenantId: string, farmerName: string) {
          setGestorTargetTenantState(tenantId);
          setGestorTargetFarmName(farmerName || tenantId);
          setGestorTargetTenant(tenantId);
        }
      })
    );
  }

  return React.createElement(SlotShell as React.ComponentType<any>, { moduleId: 'cue', accent: cueAccent },
    React.createElement('div', { className: 'space-y-4' },
    // Module header
    React.createElement('div', { className: 'bg-nkz-surface rounded-lg shadow p-4' },
      React.createElement('h2', { className: 'text-lg font-bold text-nkz-text-primary' }, 'CUE — Cuaderno de Campo'),
      React.createElement('p', { className: 'text-sm text-nkz-text-muted mt-1' }, 'SIEX (RD 1054/2022)')
    ),

    // Gestor banner when managing a specific farm (Fix #4: show farmer_name)
    isGestor && gestorTargetTenant && React.createElement('div', { className: 'flex items-center justify-between bg-nkz-info-soft border border-nkz-info/30 rounded-lg p-3 mb-3' },
      React.createElement('div', null,
        React.createElement('span', { className: 'text-sm font-medium text-nkz-info-strong' },
          'Gestionando: ' + (gestorTargetFarmName || gestorTargetTenant)
        ),
        React.createElement('span', { className: 'text-xs text-nkz-info-strong ml-2' },
          '(' + gestorTargetTenant + ')'
        )
      ),
      React.createElement('button', {
        onClick: function () {
          setGestorTargetTenantState(null);
          setGestorTargetFarmName(null);
          setGestorTargetTenant(null);
          setGestorView('dashboard');
        },
        className: 'text-xs text-nkz-info-strong hover:underline font-medium'
      }, '← Volver al dashboard')
    ),

    // Tab navigation
    React.createElement('div', { className: 'border-b border-nkz-border' },
      React.createElement('nav', { className: 'flex gap-0 -mb-px overflow-x-auto' },
        TABS.map(tab =>
          React.createElement('button', {
            key: tab.id,
            onClick: () => handleTabChange(tab.id),
            className: 'px-4 py-2 text-sm font-medium border-b-2 transition-colors whitespace-nowrap ' +
              (activeTab === tab.id
                ? 'border-nkz-success text-nkz-success-strong'
                : 'border-transparent text-nkz-text-muted hover:text-nkz-text-primary hover:border-nkz-border-strong'),
          }, tab.label)
        )
      )
    ),

    // Tab content
    React.createElement('div', { className: 'min-h-[200px]' },
      renderTabContent()
    ),

    // =========================================================================
    // Submit section (Enviar a IUWS)
    // =========================================================================
    React.createElement('div', { className: 'bg-nkz-surface rounded-lg shadow p-4' },
      React.createElement('h3', { className: 'text-md font-bold text-nkz-text-primary mb-3' }, 'Enviar a administración'),

      // Vía B — Certificado personal flow
      React.createElement('p', { className: 'text-xs text-nkz-text-muted mb-3' },
        'Vía B — Certificado personal: si la entidad habilitada no tiene sello de empresa, ',
        'suba su certificado digital (.p12/.pfx) para firma mTLS ante IUWS.'
      ),

      // Farm selector dropdown (replaces manual UUID entry)
      React.createElement('div', { className: 'mb-3' },
        React.createElement('label', { className: 'block text-sm font-medium text-nkz-text-secondary mb-1' },
          t('submit.selectFarm')
        ),
        React.createElement('select', {
          value: submitFarmId,
          onChange: function (e: React.ChangeEvent<HTMLSelectElement>) {
            setSubmitFarmId(e.target.value);
          },
          className: 'border border-nkz-border-strong rounded px-3 py-2 w-full text-sm bg-nkz-surface',
        },
          React.createElement('option', { value: '' }, t('submit.selectFarmPlaceholder')),
          ...farmsForSubmit.map(function (f: any) {
            var fid = (f.id || '').split(':').pop() || f.id;
            return React.createElement('option', { key: f.id || fid, value: fid },
              (f.name || f.nombre || fid) + (f.regepa ? ' (' + f.regepa + ')' : '')
            );
          })
        )
      ),

      // FirmaWidget
      React.createElement(FirmaWidget, {
        onCertLoaded: handleCertLoaded,
        onClear: handleCertClear,
        certLoaded: firmaLoaded,
        loading: submitLoading,
      }),

      // Submit button
      React.createElement('div', { className: 'mt-4' },
        React.createElement('button', {
          onClick: handleSubmit,
          disabled: !submitFarmId.trim() || submitLoading,
          className: 'w-full px-4 py-2.5 bg-nkz-accent-base text-nkz-text-on-accent rounded-lg hover:bg-nkz-accent-strong text-sm font-medium disabled:opacity-50',
        },
          submitLoading ? 'Enviando...' : 'Enviar a IUWS'
        )
      ),

      // Error alert
      submitError && React.createElement('div', { className: 'mt-3 bg-nkz-danger-soft border border-nkz-danger/30 rounded p-3 flex items-center gap-2' },
        React.createElement(AlertCircle, { className: 'h-4 w-4 text-nkz-danger-strong flex-shrink-0' }),
        React.createElement('span', { className: 'text-nkz-danger-strong text-sm' }, submitError)
      ),

      // Success alert
      submitResult && React.createElement('div', { className: 'mt-3 bg-nkz-success-soft border border-nkz-success/30 rounded p-3' },
        React.createElement('div', { className: 'flex items-center gap-2' },
          React.createElement('span', { className: 'text-nkz-success-strong text-sm font-medium' }, '✓ Enviado correctamente'),
          React.createElement('span', { className: 'text-nkz-success-strong text-xs' },
            'Ticket: ' + (submitResult.idTicket || 'pendiente')
          )
        ),
        submitResult.comunidad && React.createElement('div', { className: 'text-xs text-nkz-success-strong mt-1' },
          'Comunidad: ' + submitResult.comunidad
        )
      )
    )
  ));
};
