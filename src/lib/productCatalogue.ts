import { CatalogueStore, type UsedProduct } from '@nekazari/product-picker';
import { browserStorage } from '@nekazari/product-picker/react';
import { catalogosApi } from '../services/cueApi';

/** The MAPA catalogue, shared by every form; public data, the same for all tenants. */
export const productStore = new CatalogueStore({
  catalogue: (version) => catalogosApi.compacto(version),
  // The forms here treat seed and closed spaces, which the field uses of a crop say nothing about.
  coverage: () => Promise.reject(new Error('no crop coverage in these forms')),
}, browserStorage);

/** Products of the tenant's own records (the farm's, for an advisor). Never kept on the device. */
export async function loadUsedProducts(): Promise<UsedProduct[]> {
  const body = await catalogosApi.usados();
  if (!Array.isArray(body?.productos)) throw new Error('used products: odd answer');
  return (body.productos as { numero: string | null; nombre: string }[]).map((p) => ({ name: p.nombre, number: p.numero }));
}
