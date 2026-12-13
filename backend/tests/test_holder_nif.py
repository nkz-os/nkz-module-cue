"""PND-773: the NIF of the farm holder is normalised and checked before it is stored; it never appears in an error."""
import pytest

from app.holder import mask_nif, normalize_nif

DNI_LETTERS = 'TRWAGMYFPDXBNJZSQVHLCKE'


def _dni(number: int) -> str:
    return f'{number:08d}{DNI_LETTERS[number % 23]}'


def _nie(prefix: str, number: int) -> str:
    value = int({'X': '0', 'Y': '1', 'Z': '2'}[prefix] + f'{number:07d}')
    return f'{prefix}{number:07d}{DNI_LETTERS[value % 23]}'


def _cif(letter: str, digits: str, as_letter: bool = False) -> str:
    odd = sum(sum(divmod(int(d) * 2, 10)) for d in digits[0::2])
    even = sum(int(d) for d in digits[1::2])
    control = (10 - (odd + even) % 10) % 10
    return f'{letter}{digits}{"JABCDEFGHI"[control] if as_letter else control}'


@pytest.mark.parametrize('raw', [
    _dni(12345678), _dni(1), _nie('X', 1234567), _nie('Y', 7654321), _nie('Z', 1),
    _cif('B', '1234567'), _cif('A', '7654321'), _cif('P', '3100000', as_letter=True), _cif('Q', '2800000', as_letter=True),
    _cif('B', '1234567', as_letter=True),  # either control form is accepted for an entity (ASSUMPTION, see holder.py)
    'K1234567A', 'L7654321Z', 'M0000001B',
    '12345678Z', 'X1234567L', 'B12345674',  # fixed literals, not derived from the code under test
])
def test_valid_nifs_are_accepted(raw):
    assert normalize_nif(raw) == raw


def test_case_spaces_and_hyphens_are_normalised():
    assert normalize_nif(' ' + _dni(12345678).lower()[:8] + '-' + _dni(12345678)[-1].lower() + ' ') == _dni(12345678)


@pytest.mark.parametrize('raw', [
    '', '1234567', '12345678', _dni(12345678)[:-1] + ('A' if _dni(12345678)[-1] != 'A' else 'B'),
    'X1234567A' if _nie('X', 1234567)[-1] != 'A' else 'X1234567B', 'I1234567A', 'B12345678',
    _cif('B', '1234567')[:-1] + str((int(_cif('B', '1234567')[-1]) + 1) % 10), 'K123456AA', '<script>',
])
def test_invalid_nifs_are_rejected_without_echoing_the_value(raw):
    with pytest.raises(ValueError) as err:
        normalize_nif(raw)
    assert raw.strip() == '' or raw.strip().upper() not in str(err.value)


def test_the_mask_keeps_only_the_last_characters():
    assert mask_nif(_dni(12345678)) == '*****' + _dni(12345678)[-4:] and mask_nif(None) == ''
