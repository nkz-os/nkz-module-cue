import React, { useState, useRef } from 'react';
import { useTranslation } from '@nekazari/sdk';

interface FirmaWidgetProps {
  onCertLoaded: (certB64: string, password: string) => void;
  onClear: () => void;
  certLoaded: boolean;
  loading?: boolean;
}

export const FirmaWidget: React.FC<FirmaWidgetProps> = ({
  onCertLoaded,
  onClear,
  certLoaded,
  loading,
}) => {
  const { t } = useTranslation('cue');
  const [fileName, setFileName] = useState<string | null>(null);
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target?.files?.[0];
    setError(null);

    if (!file) {
      setFileName(null);
      onClear();
      return;
    }

    const ext = file.name.split('.').pop()?.toLowerCase();
    if (ext !== 'p12' && ext !== 'pfx') {
      setError(t('signature.onlyPkcs12'));
      setFileName(null);
      if (fileRef.current) fileRef.current.value = '';
      return;
    }

    if (file.size > 10 * 1024 * 1024) {
      setError(t('signature.tooLarge'));
      setFileName(null);
      if (fileRef.current) fileRef.current.value = '';
      return;
    }

    setFileName(file.name);

    // Read file as base64
    const reader = new FileReader();
    reader.onload = () => {
      const b64 = (reader.result as string).split(',')[1];
      if (b64 && password) {
        onCertLoaded(b64, password);
      }
    };
    reader.onerror = () => {
      setError(t('signature.readError'));
      setFileName(null);
    };
    reader.readAsDataURL(file);
  };

  const handlePasswordChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const pwd = e.target.value;
    setPassword(pwd);
    // Also trigger reload if file already selected
    if (fileName && fileRef.current?.files?.[0] && pwd) {
      const reader = new FileReader();
      const file = fileRef.current.files[0];
      reader.onload = () => {
        const b64 = (reader.result as string).split(',')[1];
        if (b64) onCertLoaded(b64, pwd);
      };
      reader.readAsDataURL(file);
    }
  };

  const handleClear = () => {
    setFileName(null);
    setPassword('');
    setError(null);
    if (fileRef.current) fileRef.current.value = '';
    onClear();
  };

  // Loaded state — show green badge
  if (certLoaded && fileName) {
    return React.createElement('div', { className: 'bg-nkz-success-soft border border-nkz-success/30 rounded p-3' },
      React.createElement('div', { className: 'flex items-center gap-2' },
        React.createElement('span', { className: 'text-nkz-success-strong text-sm font-medium' }, t('signature.loaded')),
        React.createElement('span', { className: 'text-nkz-success-strong text-xs' }, fileName),
        !loading && React.createElement('button', {
          onClick: handleClear,
          className: 'ml-auto text-xs text-nkz-danger-strong underline'
        }, t('signature.remove'))
      ),
      loading && React.createElement('div', { className: 'text-nkz-success-strong text-xs mt-1' }, t('signature.inServerMemory'))
    );
  }

  // Default state — file picker + password
  return React.createElement('div', { className: 'bg-nkz-warning-soft border border-nkz-warning/30 rounded p-3 space-y-3' },
    React.createElement('div', { className: 'text-sm font-medium text-nkz-warning-strong' }, t('signature.title')),

    error && React.createElement('div', { className: 'bg-nkz-danger-soft text-nkz-danger-strong text-xs p-2 rounded' }, error),

    // File input
    React.createElement('div', null,
      React.createElement('label', { className: 'block text-xs text-nkz-warning-strong mb-1' }, t('signature.fileLabel')),
      React.createElement('input', {
        ref: fileRef,
        type: 'file',
        accept: '.p12,.pfx',
        onChange: handleFileChange,
        className: 'block w-full text-sm text-nkz-text-muted file:mr-4 file:py-2 file:px-4 file:rounded file:border-0 file:text-sm file:font-medium file:bg-yellow-600 file:text-white hover:file:bg-yellow-700'
      })
    ),

    // Password
    fileName && React.createElement('div', null,
      React.createElement('label', { className: 'block text-xs text-nkz-warning-strong mb-1' }, t('signature.passwordLabel')),
      React.createElement('input', {
        type: 'password',
        value: password,
        onChange: handlePasswordChange,
        placeholder: t('signature.passwordPlaceholder'),
        className: 'border border-nkz-warning/30 rounded px-3 py-2 w-full text-sm'
      })
    ),

    fileName && !password && React.createElement('div', { className: 'text-xs text-nkz-warning-strong' },
      t('signature.passwordNeeded')
    ),

    React.createElement('p', { className: 'text-xs text-nkz-warning-strong' },
      t('signature.transport')
    )
  );
};
