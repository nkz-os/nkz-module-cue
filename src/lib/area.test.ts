import { describe, expect, it } from 'vitest';
import { eligibleAreaField } from './area';

describe('eligibleAreaField', () => {
  it('leaves the area out when the field is empty', () => {
    expect(eligibleAreaField('')).toEqual({});
    expect(eligibleAreaField('  ')).toEqual({});
    expect(eligibleAreaField(undefined)).toEqual({});
  });
  it('sends what was typed, zero included, for the backend to judge', () => {
    expect(eligibleAreaField('1.25')).toEqual({ superficie_admisible_ha: 1.25 });
    expect(eligibleAreaField('0')).toEqual({ superficie_admisible_ha: 0 });
  });
});
