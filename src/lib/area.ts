/**
 * The eligible area of an enclosure as the API takes it: left out when the field is empty, so no
 * false zero is stored; otherwise the number the person typed, which the backend checks (> 0).
 */
export function eligibleAreaField(raw: string | number | null | undefined): { superficie_admisible_ha?: number } {
  if (raw === null || raw === undefined || String(raw).trim() === '') return {};
  return { superficie_admisible_ha: Number(raw) };
}
