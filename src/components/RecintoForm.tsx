import React, { useState } from 'react';
import { useTranslation } from '@nekazari/sdk';
import { recintosApi } from '../services/cueApi';
import { eligibleAreaField } from '../lib/area';
import { areaEmptiedProblem, readArea } from '../lib/declarationFlow';
import { shownFailure } from '../lib/failure';

/** What the backend answers about the area, in the person's words; anything else, the general save failure. */
const AREA_ERRORS: Record<string, string> = { area_invalid: 'flow.areaInvalid', area_conflict: 'flow.areaInvalid', null_value: 'flow.areaCannotBeEmptied' };
import { Loader2, AlertCircle, CheckCircle, ArrowLeft, MapPin } from 'lucide-react';

interface RecintoFormProps {
  declaracionId: string;
  onSaved: () => void;
  recinto?: any;
}

export const RecintoForm: React.FC<RecintoFormProps> = ({ declaracionId, onSaved, recinto }) => {
  const { t } = useTranslation('cue');
  const [referenciaSigpac, setReferenciaSigpac] = useState(
    recinto?.sigpacReference || recinto?.referencia_sigpac || ''
  );
  // The backend's read view gives the area under one key, whatever shape was stored (None for an old 0).
  const [superficieAdmisible, setSuperficieAdmisible] = useState(
    recinto?.superficie_admisible_ha != null ? String(recinto.superficie_admisible_ha) : ''
  );
  const [geometria, setGeometria] = useState(
    recinto?.geometria || recinto?.geometry || null
  );
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [geoText, setGeoText] = useState('');
  // A number field the browser cannot read gives an empty value: it is refused, never saved as «no area».
  const [areaUnreadable, setAreaUnreadable] = useState(false);

  const isEdit = !!recinto;

  const handleGeoPaste = function () {
    try {
      var parsed = JSON.parse(geoText);
      if (parsed.type === 'Polygon') {
        setGeometria(parsed);
        setGeoText('');
        setError(null);
      } else {
        setError(t('enclosures.onlyPolygons'));
      }
    } catch (_e) {
      setError(t('enclosures.invalidJson'));
    }
  };

  const handleSubmit = function (e: React.FormEvent) {
    if (e && e.preventDefault) e.preventDefault();
    // A declared eligible area can be corrected, never blanked: to take it away the enclosure is removed.
    if (isEdit && areaEmptiedProblem(recinto?.superficie_admisible_ha, superficieAdmisible)) {
      setError(t('flow.areaCannotBeEmptied'));
      return;
    }
    if (areaUnreadable || readArea(String(superficieAdmisible)) === null) {
      setError(t('flow.areaInvalid'));
      return;
    }
    setLoading(true);
    setError(null);
    setSuccess(null);

    var data: Record<string, any> = {
      declaracion_id: declaracionId,
      referencia_sigpac: referenciaSigpac,
      ...eligibleAreaField(superficieAdmisible),
    };
    if (geometria) data.geometria = geometria;

    var promise = recinto
      ? recintosApi.update(recinto.id || recinto.orion_entity_id, data)
      : recintosApi.create(data);

    promise
      .then(function () {
        setSuccess(isEdit ? t('enclosures.updated') : t('enclosures.created'));
        setLoading(false);
        if (!isEdit) {
          setReferenciaSigpac('');
          setSuperficieAdmisible('');
          setGeometria(null);
        }
        setTimeout(function () { onSaved(); }, 1500);
      })
      .catch(function (err: any) {
        const key = AREA_ERRORS[String(err?.error || '')];
        setError(key ? t(key) : shownFailure(err, t('enclosures.saveError'), 'enclosure not saved'));
        setLoading(false);
      });
  };

  return React.createElement('div', { className: 'space-y-3' },
    // Header
    React.createElement('div', { className: 'flex items-center gap-2' },
      React.createElement('button', {
        onClick: onSaved,
        className: 'text-nkz-text-muted hover:text-nkz-text-primary p-1',
      },
        React.createElement(ArrowLeft, { className: 'h-5 w-5' })
      ),
      React.createElement('h3', { className: 'text-lg font-semibold text-nkz-text-primary' },
        isEdit ? t('enclosures.titleEdit') : t('enclosures.titleNew')
      )
    ),

    // Success
    success
      ? React.createElement('div', { className: 'bg-nkz-success-soft border border-nkz-success/30 rounded p-3 flex items-center gap-2' },
          React.createElement(CheckCircle, { className: 'h-5 w-5 text-nkz-success-strong flex-shrink-0' }),
          React.createElement('span', { className: 'text-nkz-success-strong text-sm' }, success)
        )
      : null,

    // Error
    error
      ? React.createElement('div', { className: 'bg-nkz-danger-soft border border-nkz-danger/30 rounded p-3 flex items-center gap-2' },
          React.createElement(AlertCircle, { className: 'h-5 w-5 text-nkz-danger-strong flex-shrink-0' }),
          React.createElement('span', { className: 'text-nkz-danger-strong text-sm' }, error)
        )
      : null,

    // Form
    React.createElement('form', { onSubmit: handleSubmit, className: 'space-y-3' },
      // Referencia SIGPAC
      React.createElement('div', null,
        React.createElement('label', { className: 'block text-sm font-medium text-nkz-text-secondary mb-1' },
          t('enclosures.sigpacReference')
        ),
        React.createElement('input', {
          type: 'text',
          value: referenciaSigpac,
          onChange: function (e: React.ChangeEvent<HTMLInputElement>) {
            setReferenciaSigpac(e.target.value);
          },
          placeholder: '31:230:0:0:0:243:9003',
          className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded px-3 py-2 w-full text-sm font-mono',
        })
      ),

      // Superficie admisible
      React.createElement('div', null,
        React.createElement('label', { className: 'block text-sm font-medium text-nkz-text-secondary mb-1' },
          t('enclosures.eligibleArea')
        ),
        React.createElement('input', {
          type: 'number',
          step: '0.01',
          min: '0',
          value: superficieAdmisible,
          onChange: function (e: React.ChangeEvent<HTMLInputElement>) {
            setSuperficieAdmisible(e.target.value);
            setAreaUnreadable(Boolean(e.target.validity?.badInput));
          },
          className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded px-3 py-2 w-full text-sm',
        }),
        isEdit && recinto?.superficie_admisible_ha != null
          ? React.createElement('p', { className: 'text-xs text-nkz-text-muted mt-1' }, t('flow.areaRemoveHint'))
          : null
      ),

      // GeoJSON paste area
      React.createElement('div', null,
        React.createElement('label', { className: 'block text-sm font-medium text-nkz-text-secondary mb-1' },
          t('enclosures.geometry')
        ),
        React.createElement('div', { className: 'relative' },
          React.createElement('textarea', {
            value: geoText,
            onChange: function (e: React.ChangeEvent<HTMLTextAreaElement>) {
              setGeoText(e.target.value);
            },
            placeholder: t('enclosures.geometryPlaceholder'),
            rows: 4,
            className: 'bg-nkz-surface text-nkz-text-primary border border-nkz-border-strong rounded px-3 py-2 w-full text-sm font-mono resize-vertical',
          }),
        ),
        React.createElement('div', { className: 'flex items-center gap-2 mt-1' },
          React.createElement('button', {
            type: 'button',
            onClick: handleGeoPaste,
            disabled: !geoText.trim(),
            className: 'px-3 py-1 bg-blue-600 text-white rounded text-sm hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed flex items-center gap-1',
          },
            React.createElement(MapPin, { className: 'h-3.5 w-3.5' }),
            t('enclosures.useGeometry')
          ),
          geometria
            ? React.createElement('span', { className: 'text-nkz-success-strong text-xs flex items-center gap-1' },
                React.createElement(CheckCircle, { className: 'h-3 w-3' }),
                t('enclosures.geometryLoaded')
              )
            : null
        )
      ),

      // Submit
      React.createElement('div', { className: 'flex gap-2 pt-2' },
        React.createElement('button', {
          type: 'button',
          onClick: onSaved,
          className: 'border border-nkz-border-strong text-nkz-text-secondary px-4 py-2 rounded hover:bg-nkz-surface-sunken text-sm',
          disabled: loading,
        }, t('common.cancel')),
        React.createElement('button', {
          type: 'submit',
          disabled: loading || !!success,
          className: 'bg-nkz-accent-base text-nkz-text-on-accent px-4 py-2 rounded hover:bg-nkz-accent-strong text-sm flex items-center gap-2 disabled:opacity-50',
        },
          loading
            ? React.createElement(Loader2, { className: 'h-4 w-4 animate-spin' })
            : null,
          loading
            ? t('common.saving')
            : (isEdit ? t('enclosures.update') : t('enclosures.create'))
        )
      )
    )
  );
};
