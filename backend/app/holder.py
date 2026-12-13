"""The holder of a farm (PND-773): who the notebook's block 1 and the SIEX header name.

Personal data, so it lives in CUE's own table ``cue_titular_explotacion`` (like the applicator and adviser
masters), keyed by tenant and farm, and never in the broker. The NIF is normalised and checked before it is
stored, and never written to a log or an error message.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

# DNI and NIE control letter: the number modulo 23 indexes this table; an NIE swaps X/Y/Z for 0/1/2.
# ASSUMPTION: the Ministry of the Interior's published algorithm (its page could not be read on 13-12; neither
# RD 1065/2007 nor Orden EHA/451/2008 gives the arithmetic).
_DNI_LETTERS = 'TRWAGMYFPDXBNJZSQVHLCKE'
_NIE_PREFIX = {'X': '0', 'Y': '1', 'Z': '2'}
# Orden EHA/451/2008 arts. 3-5: the first letter of an entity's NIF.
_ENTITY_KEYS = frozenset('ABCDEFGHJNPQRSUVW')
# RD 1065/2007 arts. 19.2 and 20.2: K, L and M with seven characters and an alphabetic check character.
_KLM = re.compile(r'[KLM][0-9]{7}[A-Z]')
_DNI = re.compile(r'[0-9]{8}[A-Z]')
_NIE = re.compile(r'[XYZ][0-9]{7}[A-Z]')
_ENTITY = re.compile(r'[A-Z][0-9]{7}[0-9A-J]')

PERSON_KINDS = ('fisica', 'juridica')
TEXT_FIELDS = ('nombre_o_razon_social', 'apellidos', 'domicilio', 'cp', 'municipio', 'provincia', 'telefono',
               'email', 'representante_nombre')
_MAX_TEXT = 255


def _entity_control(digits: str) -> int:
    # ASSUMPTION: the usual control of an entity NIF; the Orden does not publish it. Either form (digit or the
    # letter JABCDEFGHI it maps to) is accepted for every key, so no valid NIF is refused on that choice.
    odd = sum(sum(divmod(int(d) * 2, 10)) for d in digits[0::2])
    even = sum(int(d) for d in digits[1::2])
    return (10 - (odd + even) % 10) % 10


def normalize_nif(raw: Any) -> str:
    """The NIF in upper case without spaces or hyphens, or ValueError (whose text never carries the value)."""
    value = re.sub(r'[\s-]', '', str(raw or '')).upper()
    if _DNI.fullmatch(value):
        ok = _DNI_LETTERS[int(value[:8]) % 23] == value[8]
    elif _NIE.fullmatch(value):
        ok = _DNI_LETTERS[int(_NIE_PREFIX[value[0]] + value[1:8]) % 23] == value[8]
    elif _KLM.fullmatch(value):
        ok = True  # ASSUMPTION: the check character's arithmetic is not published; the format is checked.
    elif _ENTITY.fullmatch(value) and value[0] in _ENTITY_KEYS:
        control = _entity_control(value[1:8])
        ok = value[8] in (str(control), 'JABCDEFGHI'[control])
    else:
        ok = False
    if not ok:
        raise ValueError('nif_invalido')
    return value


def mask_nif(nif: Optional[str]) -> str:
    """A NIF for a log line: only its last four characters."""
    return f'*****{nif[-4:]}' if nif else ''


def clean_holder(body: Any) -> Dict[str, Any]:
    """The holder fields of a request, checked; ValueError names the field, never its value."""
    if not isinstance(body, dict):
        raise ValueError('titular_invalido')
    kind = body.get('tipo_persona') or 'fisica'
    if kind not in PERSON_KINDS:
        raise ValueError('tipo_persona_invalido')
    holder: Dict[str, Any] = {'tipo_persona': kind, 'nif': normalize_nif(body.get('nif'))}
    for field in TEXT_FIELDS:
        text = str(body.get(field) or '').strip()
        if len(text) > _MAX_TEXT:
            raise ValueError(f'{field}_demasiado_largo')
        if '\x00' in text:
            raise ValueError(f'{field}_invalido')
        holder[field] = text or None
    if not holder['nombre_o_razon_social']:
        raise ValueError('nombre_o_razon_social_obligatorio')
    represented = body.get('representante_nif')
    try:
        holder['representante_nif'] = normalize_nif(represented) if represented else None
    except ValueError:
        raise ValueError('representante_nif_invalido') from None
    return holder


_COLUMNS = ('tipo_persona', 'nif') + TEXT_FIELDS + ('representante_nif',)


def upsert_holder(cur, tenant_id: str, farm_id: str, holder: Dict[str, Any]) -> None:
    """Write the holder of one farm in the caller's transaction (the route commits it with the broker write)."""
    cols = ', '.join(_COLUMNS)
    marks = ', '.join(['%s'] * len(_COLUMNS))
    updates = ', '.join(f'{c} = EXCLUDED.{c}' for c in _COLUMNS)
    cur.execute(
        f'INSERT INTO cue_titular_explotacion (tenant_id, farm_id, {cols}) VALUES (%s, %s, {marks}) '
        f'ON CONFLICT (tenant_id, farm_id) DO UPDATE SET {updates}, actualizado_en = NOW()',
        (tenant_id, farm_id, *[holder.get(c) for c in _COLUMNS]),
    )


def holders_of(cur, tenant_id: str, farm_ids=None) -> Dict[str, Dict[str, Any]]:
    """The holders of the tenant's farms (or of the given farms), by farm id."""
    sql = f'SELECT farm_id, {", ".join(_COLUMNS)} FROM cue_titular_explotacion WHERE tenant_id = %s'
    params: list = [tenant_id]
    if farm_ids is not None:
        sql += ' AND farm_id = ANY(%s)'
        params.append(list(farm_ids))
    cur.execute(sql, params)
    out = {}
    for row in cur.fetchall():
        row = dict(row) if not isinstance(row, dict) else row
        out[row['farm_id']] = {c: row.get(c) for c in _COLUMNS}
    return out
