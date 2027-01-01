import { describe, expect, it } from 'vitest';
import {
  areaInput, readArea, cadastralInstalled, hectares, pointInShape, sigpacUseLabel, tapWarning,
  areaEmptiedProblem, declarationBody, draftProblems, linkedId, lookupFailureKey, plain, selectedParcel, shortId,
  newEnclosureId, saveOutcome, tapProblem, tappedEnclosureBody,
} from './declarationFlow';

const POLY = { type: 'Polygon', coordinates: [[[0, 0], [1, 0], [1, 1], [0, 0]]] };
const AT = { reference: '31:1:0:0:1:2:3', sigpacUse: 'TA', areaHa: 1.82, geometry: POLY };

describe('the notebook flow, without the screen', () => {
  it('cuts the short id the declaration and enclosure routes take', () => {
    expect(shortId('urn:ngsi-ld:AgriCropDeclaration:acme:d1')).toBe('d1');
    expect(shortId('d1')).toBe('d1');
    expect(shortId(null)).toBe('');
  });

  it('takes only a parcel from the map selection', () => {
    expect(selectedParcel({ selectedEntityId: 'urn:ngsi-ld:AgriParcel:u-1', selectedEntityType: 'AgriParcel' })).toBe('urn:ngsi-ld:AgriParcel:u-1');
    expect(selectedParcel({ selectedEntityId: 'urn:ngsi-ld:AgriParcel:u-1', selectedEntityType: null })).toBe('urn:ngsi-ld:AgriParcel:u-1');
    expect(selectedParcel({ selectedEntityId: 'urn:ngsi-ld:Device:x', selectedEntityType: 'Device' })).toBeNull();
    expect(selectedParcel({ selectedEntityId: null })).toBeNull();
    expect(selectedParcel(null)).toBeNull();
  });

  it('reads a relationship and a value in any of the shapes the API gives', () => {
    expect(linkedId('urn:ngsi-ld:AgriFarm:current:1')).toBe('urn:ngsi-ld:AgriFarm:current:1');
    expect(linkedId({ type: 'Relationship', object: 'urn:f' })).toBe('urn:f');
    expect(linkedId(undefined)).toBeNull();
    expect(linkedId('')).toBeNull();
    expect(plain({ value: 2027 })).toBe(2027);
    expect(plain('trigo')).toBe('trigo');
  });

  it('asks for a campaign year and a crop, and a positive area only when one is typed', () => {
    expect(draftProblems({ campanya: '2027', cultivo: 'trigo', superficie: '' })).toEqual([]);
    expect(draftProblems({ campanya: '27', cultivo: ' ', superficie: '0' })).toEqual(['campaign_required', 'crop_required', 'area_invalid']);
    expect(draftProblems({ campanya: '2101', cultivo: 'x', superficie: '-1' })).toEqual(['campaign_required', 'area_invalid']);
    expect(draftProblems({ campanya: '2027', cultivo: 'x', superficie: '4,2' })).toEqual([]);
  });

  it('sends the parcel of step 1, the year as a number, and the area only when typed', () => {
    expect(declarationBody('urn:p', { campanya: '2027', cultivo: ' trigo ', superficie: '' }))
      .toEqual({ parcela_id: 'urn:p', campanya: 2027, cultivo: 'trigo' });
    expect(declarationBody('urn:p', { campanya: '2027', cultivo: 'trigo', superficie: '4,2' }))
      .toEqual({ parcela_id: 'urn:p', campanya: 2027, cultivo: 'trigo', superficie_ha: 4.2 });
  });

  it('refuses a recinto in several pieces and one already in the declaration', () => {
    expect(tapProblem(AT, [])).toBeNull();
    expect(tapProblem({ ...AT, geometry: { type: 'MultiPolygon', coordinates: [] } }, [])).toBe('multipolygon');
    expect(tapProblem(AT, [AT.reference])).toBe('already_added');
  });

  it('builds a tapped recinto from the lookup, with the area as confirmed', () => {
    expect(tappedEnclosureBody('d1', AT, '1,5')).toEqual({ declaracion_id: 'd1', referencia_sigpac: AT.reference, geometria: POLY, superficie_admisible_ha: 1.5 });
    expect(tappedEnclosureBody('d1', AT, ' ')).toEqual({ declaracion_id: 'd1', referencia_sigpac: AT.reference, geometria: POLY });
    expect(tappedEnclosureBody('d1', AT, '', 'k-1')).toEqual({ declaracion_id: 'd1', referencia_sigpac: AT.reference, geometria: POLY, id: 'k-1' });
  });

  it('counts a row as saved only when the answer names it, by index or by id', () => {
    const ids = ['a-1', 'b-2', 'c-3'];
    expect(saveOutcome(ids, { results: [{ index: 0 }, { index: 2 }], error_details: [{ index: 1, error: 'x' }] }))
      .toEqual({ saved: [0, 2], failed: [1], unknown: [] });
    expect(saveOutcome(ids, { results: [{ id: 'a-1', status: 'created' }], error_details: [{ index: 2, id: 'c-3', error: 'x' }] }))
      .toEqual({ saved: [0], failed: [2], unknown: [1] });
    expect(saveOutcome(ids, { results: [{ id: 'urn:ngsi-ld:SigpacEnclosure:acme:b-2' }] })).toEqual({ saved: [1], failed: [], unknown: [0, 2] });
    expect(saveOutcome(ids, {})).toEqual({ saved: [], failed: [], unknown: [0, 1, 2] });
    expect(saveOutcome(ids, undefined)).toEqual({ saved: [], failed: [], unknown: [0, 1, 2] });
  });

  it('gives each picked enclosure an id the module accepts, never the same twice', () => {
    const ids = Array.from({ length: 50 }, () => newEnclosureId());
    expect(ids.every((x) => /^[A-Za-z0-9-]+$/.test(x))).toBe(true);
    expect(new Set(ids).size).toBe(50);
  });

  it('names each answer of the SIGPAC lookup, and opens the pasted form when the lookup is not reachable', () => {
    expect(lookupFailureKey(404, 'no_enclosure')).toEqual({ key: 'flow.tap.noEnclosure', advanced: false });
    expect(lookupFailureKey(422, 'outside_coverage')).toEqual({ key: 'flow.tap.outsideCoverage', advanced: false });
    expect(lookupFailureKey(503)).toEqual({ key: 'flow.tap.serviceDown', advanced: false });
    expect(lookupFailureKey(0)).toEqual({ key: 'flow.tap.serviceDown', advanced: false });
    for (const status of [401, 403]) expect(lookupFailureKey(status)).toEqual({ key: 'flow.tap.noAccess', advanced: true });
    expect(lookupFailureKey(404)).toEqual({ key: 'flow.tap.unavailable', advanced: true });
  });

  it('never lets a declared area be blanked', () => {
    expect(areaEmptiedProblem(2.35, '')).toBe(true);
    expect(areaEmptiedProblem(2.35, '3')).toBe(false);
    expect(areaEmptiedProblem(null, '')).toBe(false);
  });

  it('knows a point inside a parcel, holes and several pieces included', () => {
    const ring = [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]];
    const hole = [[4, 4], [6, 4], [6, 6], [4, 6], [4, 4]];
    expect(pointInShape([2, 2], { type: 'Polygon', coordinates: [ring, hole] })).toBe(true);
    expect(pointInShape([5, 5], { type: 'Polygon', coordinates: [ring, hole] })).toBe(false);
    expect(pointInShape([25, 5], { type: 'MultiPolygon', coordinates: [[ring], [[[20, 0], [30, 0], [30, 10], [20, 0]]]] })).toBe(true);
    expect(pointInShape([50, 50], { type: 'Polygon', coordinates: [ring] })).toBe(false);
    expect(pointInShape([1, 1], null)).toBeNull();
  });

  it('warns when the tapped recinto may belong elsewhere, never when it cannot tell', () => {
    const shape = { type: 'Polygon', coordinates: [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]] };
    const tapped = (inParcel: string | null, at: [number, number]) => ({ e: { ...AT, inParcel }, at });
    expect(tapWarning(tapped('urn:other', [5, 5]), 'urn:p', shape)).toBe('other_parcel');
    expect(tapWarning(tapped('urn:p', [50, 50]), 'urn:p', shape)).toBeNull();
    expect(tapWarning(tapped(null, [50, 50]), 'urn:p', shape)).toBe('outside_parcel');
    expect(tapWarning(tapped(null, [5, 5]), 'urn:p', shape)).toBeNull();
    expect(tapWarning(tapped(null, [50, 50]), 'urn:p', null)).toBeNull();
  });

  it('writes hectares and SIGPAC uses for people', () => {
    expect(hectares(1.82, 'es')).toBe('1,82');
    expect(hectares(1.82, 'en')).toBe('1.82');
    expect(hectares(2.3456, 'es')).toBe('2,35');
    expect(sigpacUseLabel('TA', () => 'Tierra arable')).toBe('Tierra arable (TA)');
    expect(sigpacUseLabel('XX', () => null)).toBe('XX');
    expect(sigpacUseLabel(null, () => 'x')).toBe('—');
  });

  it('reads the cadastral module from the host list, and "not known" when the list is not there', () => {
    expect(cadastralInstalled([{ id: 'catastro-spain' }])).toBe(true);
    expect(cadastralInstalled([{ id: 'cue' }])).toBe(false);
    expect(cadastralInstalled(undefined)).toBeNull();
  });

  it('reads an area as people type it, and refuses what it cannot read', () => {
    expect(readArea('')).toBeUndefined();
    expect(readArea(' 1,82 ')).toBe(1.82);
    expect(readArea('1.82')).toBe(1.82);
    for (const bad of ['2,5 ha', '1.234,5', '1,234.56', '0', '-1', 'abc']) expect(readArea(bad)).toBeNull();
    expect(areaInput(12345.6, 'es')).toBe('12345,6');
    expect(areaInput(1234.567, 'en')).toBe('1234.57');
    expect(readArea(areaInput(12345.6, 'es'))).toBe(12345.6);
  });
});
