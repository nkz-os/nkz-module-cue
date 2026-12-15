"""A campaign notebook built from fake sources: the broker's entities and cue's ledger rows.

The ledger goes through the real ``_export_row``, so the notebook is tested on the rows the CSV and JSON print.
"""
from contextlib import ExitStack
from datetime import date
from unittest.mock import patch

from app import siex_records as sr
from app.notebook_aggregator import build_campaign_notebook

ANNEX = {'dia': '2026-04-15', 'producto': 'Fungicida Pro', 'numero_registro': 'ES-00123', 'dosis': 1.2,
         'unidad_dosis': 'L/ha', 'superficie_tratada_ha': 10.0, 'plaga': 'Roya parda', 'version': 1, 'faltan': []}


def record(operation, estado='vigente', legal=None, snapshot=None, **over):
    """A ledger row. ``legal`` is laid over a complete treatment; ``{}`` as ``campos_legales`` = no legal copy."""
    urn = (operation or 'urn:ngsi-ld:AgriPhytosanitary:acme:direct').replace('AgriParcelOperation', 'AgriPhytosanitary')
    return {'urn': urn, 'operation_urn': operation, 'version': 1, 'estado': estado, 'validacion_estado': None,
            'validacion_detalle': None, 'campos_legales': dict(ANNEX, **(legal or {})), 'snapshot': snapshot or {}, **over}


def _day(row):
    return (row['campos_legales'] or {}).get('dia') or (row['snapshot'].get('dt') or {}).get('value')


def export(ledger, desde, hasta):
    return [sr._export_row(r) for r in sorted(ledger, key=lambda r: (_day(r), r['urn']))
            if desde.isoformat() <= _day(r) <= hasta.isoformat()]


def build(entities, ledger=(), fertilizations=None, campaign=2026, masters=([], []), holders=None, query=None, **kw):
    """``entities``: type -> list. ``fertilizations``: operation URN -> state of its AgriFertilize record."""
    states = {r['operation_urn']: r['estado'] for r in ledger}

    def fake_states(tenant, entity_type, urns):
        known = states if entity_type == 'AgriPhytosanitary' else (fertilizations or {})
        return {u: known[u] for u in urns if u in known}
    with ExitStack() as s:
        for target, how in (
            ('app.orion_client.query_entities', {'side_effect': query or (lambda t, *a: (200, entities.get(t, [])))}),
            ('app.notebook_aggregator._fetch_legal_masters', {'return_value': masters}),
            ('app.notebook_aggregator.load_holders', {'return_value': {}} if holders is None else holders),
            ('app.notebook_aggregator._fetch_record_states', {'side_effect': fake_states}),
            ('app.siex_records._fetch_record_states', {'side_effect': fake_states}),
            ('app.siex_records.export_register', {'side_effect': lambda t, a, b: export(ledger, a, b)}),
            ('app.notebook_aggregator.fetch_fast_plan_summary', {'return_value': kw.pop('fast_plan', None)}),
        ):
            s.enter_context(patch(target, **how))
        return build_campaign_notebook('acme', campaign, **kw)


CAMPAIGN = (date(2026, 1, 1), date(2026, 12, 31))
