import { i18n } from '@nekazari/sdk';
import { productPickerLocales } from '@nekazari/product-picker';
import en from './locales/en.json';
import es from './locales/es.json';

const NS = 'cue';

function register(): void {
  const add = i18n && 'addResourceBundle' in i18n ? i18n.addResourceBundle : undefined;
  if (typeof add !== 'function') return;
  const { en: pickerEn, es: pickerEs } = productPickerLocales;
  add.call(i18n, 'en', NS, { ...en, productPicker: pickerEn }, true, true);
  add.call(i18n, 'es', NS, { ...es, productPicker: pickerEs }, true, true);
}

register();
