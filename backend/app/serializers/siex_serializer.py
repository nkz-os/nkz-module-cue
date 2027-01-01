#!/usr/bin/env python3
# =============================================================================
# SIEX Anti-Corruption Layer -- NGSI-LD -> XML Serializer
# =============================================================================
# Translates NGSI-LD entity graphs into SIEX-compliant XML validated
# against FEGA XSD schemas (Anexo VI, v3.11.4).
#
# Supports 3 payload types:
#   - Alta: new submission
#   - Modificacion: amendment (references original csv_trace_id)
#   - Anulacion: cancellation (references original csv_trace_id + motivo)
#
# NGSI-LD is a graph model (JSON-LD with Relationships).
# FEGA requires hierarchical XML with strict element ordering.
# This is NOT a 1:1 mapping. The serializer resolves NGSI-LD
# Relationships and produces XML matching XSD sequences exactly.

import os
import logging
from datetime import date
from typing import Optional, Dict, Any, List, Tuple
from xml.sax.saxutils import escape as xml_escape
import xmlschema

logger = logging.getLogger(__name__)

# XSD schema directory
XSD_DIR = os.path.join(os.path.dirname(__file__), 'xsd')

# Orion-LD client URL (for resolving relationships)
ORION_URL = os.getenv('ORION_URL', 'http://orion-ld-service:1026')

# ---------------------------------------------------------------------------
# Ordered field maps -- dict is insertion-ordered (Python 3.7+), so each map
# MUST list elements in the exact XSD sequence order.
# ---------------------------------------------------------------------------

# ExplotacionType (farm section in the root, not Cabecera)
# XSD sequence: Nombre, Municipio, Provincia, Parcelas
FIELD_MAP_FARM: List[Tuple[str, str]] = [
    ('address.addressLocality', 'Municipio'),
    ('address.addressRegion', 'Provincia'),
]

# ParcelaType
# XSD sequence: Nombre, Cultivo, SuperficieHA, SistemaRiego, Recintos
# Supports both core/CUE keys (cropType, irrigation) and legacy aliases (hasCrop, irrigationSystem).
FIELD_MAP_PARCEL: List[Tuple[str, str]] = [
    ('name', 'Nombre'),
    ('cropType|hasCrop', 'Cultivo'),
    ('area', 'SuperficieHA'),
    ('irrigation|irrigationSystem', 'SistemaRiego'),
]

# RecintoType
# XSD sequence: ReferenciaSIGPAC, SuperficieAdmisibleHA, Geometria
FIELD_MAP_ENCLOSURE: List[Tuple[str, str]] = [
    ('sigpacReference', 'ReferenciaSIGPAC'),
    ('eligibleArea', 'SuperficieAdmisibleHA'),
]

# TratamientoFitoType -- EXACT XSD order (every element must be in sequence)
# FechaAplicacion, ProductoROPORef, Dosis, UnidadDosis, Plaga,
# Equipo?, Aplicador?, Hora?, ParcelaRef
FIELD_MAP_TREATMENT: List[Tuple[str, str]] = [
    ('dateObserved', 'FechaAplicacion'),
    ('productoROPORef', 'ProductoROPORef'),
    ('plagaObjeto', 'Plaga'),
    ('equipoAplicacion', 'Equipo'),
    ('aplicador', 'Aplicador'),
    ('horaAplicacion', 'Hora'),
]

# FertilizacionType -- EXACT XSD order
# FechaAplicacion, TipoFertilizante, DosisKGHA, ContenidoNPCT?,
# ContenidoPPCT?, ParcelaRef
FIELD_MAP_FERTILIZATION: List[Tuple[str, str]] = [
    ('dateObserved', 'FechaAplicacion'),
    ('tipoFertilizante', 'TipoFertilizante'),
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_ngsi_value(attr: Any) -> Any:
    """Extract the actual value from an NGSI-LD attribute dict.

    NGSI-LD attributes are wrapped in Property objects:
        {'type': 'Property', 'value': actual_value}

    Relationships have:
        {'type': 'Relationship', 'object': 'urn:ngsi-ld:...'}

    This function recursively unwraps until it finds a plain value.
    """
    if isinstance(attr, dict):
        if 'value' in attr:
            return _get_ngsi_value(attr['value'])
        if 'object' in attr:
            return attr['object']
    return attr


def _text(element_name: str, value: Any) -> str:
    """Build an XML text element: <Name>escaped_value</Name>.

    All text values are XML-escaped to prevent injection attacks.
    Characters <, >, &, ", ' are converted to their entity references.
    Element names are NOT escaped (they are controlled by code, not user input).
    """
    return f'<{element_name}>{xml_escape(str(value))}</{element_name}>'


def _element(element_name: str, children: List[str]) -> str:
    """Build an XML element with children, filtering out empty strings."""
    inner = '\n'.join(c for c in children if c)
    return f'<{element_name}>\n{inner}\n</{element_name}>'


def _resolve_nested_attr(entity: dict, dotted_key: str) -> Any:
    """Resolve a dotted key like 'address.addressLocality' on an entity dict."""
    parts = dotted_key.split('.')
    current = entity
    for part in parts:
        if isinstance(current, dict):
            current = current.get(part, {})
        else:
            return None
    return current


def _resolve_field(entity: dict, key_spec: str) -> Any:
    """Resolve a field spec supporting dotted keys and '|'-separated fallback aliases."""
    for candidate in key_spec.split('|'):
        if '.' in candidate:
            val = _resolve_nested_attr(entity, candidate)
        else:
            val = entity.get(candidate, '')
        val = _get_ngsi_value(val)
        if val not in (None, '', {}):
            return val
    return ''


def _map_fields(entity: dict, field_map: List[Tuple[str, str]]) -> List[str]:
    """Apply a field map to an entity, returning a list of XML text elements.

    Only produces elements for non-empty values. Handles nested attributes
    via dotted keys, '|'-separated fallback keys, and NGSI-LD Property/Relationship unwrapping.
    """
    children: List[str] = []
    for ngsi_key, xml_key in field_map:
        val = _resolve_field(entity, ngsi_key)
        if val not in (None, '', {}):
            if ngsi_key == 'area' and isinstance(val, dict):
                val = val.get('value', val)
            children.append(_text(xml_key, str(val)))
    return children


# ---------------------------------------------------------------------------
# Public builders
# ---------------------------------------------------------------------------

def build_farm_xml(farm: dict) -> str:
    """Build XML for an AgriFarm entity (Explotacion section).

    NOTE: This is a standalone builder for use outside the main pipeline.
    The main pipeline (serialize_explotacion_to_xml) builds Explotacion
    directly with Cabecera fields in the header and only Nombre, Municipio,
    Provincia in the farm block.
    """
    children: List[str] = []
    # Nombre first
    name = _get_ngsi_value(farm.get('name', ''))
    if name:
        children.append(_text('Nombre', str(name)))

    # Municipio, Provincia from address
    for ngsi_key, xml_key in FIELD_MAP_FARM:
        if '.' in ngsi_key:
            parts = ngsi_key.split('.')
            val = farm.get(parts[0], {})
            if isinstance(val, dict):
                val = val.get(parts[1], '')
        else:
            val = farm.get(ngsi_key, '')
        val = _get_ngsi_value(val)
        if val:
            children.append(_text(xml_key, str(val)))

    return _element('Explotacion', children)


def build_parcel_xml(parcel: dict) -> str:
    """Build XML for an AgriParcel entity (Parcela section).

    XSD sequence: Nombre, Cultivo, SuperficieHA, SistemaRiego, Recintos
    """
    children = _map_fields(parcel, FIELD_MAP_PARCEL)
    return _element('Parcela', children)


def build_enclosure_xml(enclosure: dict) -> str:
    """Build XML for a SigpacEnclosure entity (Recinto section).

    XSD sequence: ReferenciaSIGPAC, SuperficieAdmisibleHA, Geometria
    """
    children: List[str] = []
    for ngsi_key, xml_key in FIELD_MAP_ENCLOSURE:
        val = _get_ngsi_value(enclosure.get(ngsi_key, ''))
        if isinstance(val, dict):
            val = val.get('value', val)
        if ngsi_key == 'eligibleArea':
            # A legal figure: written only when declared and positive, never a 0 for a missing area.
            if isinstance(val, bool) or not isinstance(val, (int, float)) or val <= 0:
                continue
        if val:
            children.append(_text(xml_key, str(val)))

    # Geometry (GeoJSON location) -- last in RecintoType XSD sequence
    location = enclosure.get('location', {})
    geom = _get_ngsi_value(location)
    if geom and isinstance(geom, dict):
        geo_type = geom.get('type', 'Polygon')
        coords = str(geom.get('coordinates', ''))
        children.append(_element('Geometria', [
            _text('Tipo', geo_type),
            _text('Coordenadas', coords),
        ]))

    return _element('Recinto', children)


def _record_parcel(record: dict) -> Any:
    """Parcel link of a record; the broker may return it as refAgriParcel (same IRI)."""
    return _get_ngsi_value(record.get('hasAgriParcel') or record.get('refAgriParcel') or '')


def _official_part(attr: Any, key: str) -> Any:
    """Read ``key`` from an object-valued official property (subtype, measure)."""
    obj = attr.get('value') if isinstance(attr, dict) and attr.get('type') == 'Property' else attr
    return obj.get(key) if isinstance(obj, dict) else None


def build_treatment_xml(treatment: dict) -> str:
    """Build XML for an AgriPhytosanitary record (official Smart Data Models attributes).

    XSD sequence (TratamientoFitoType):
      FechaAplicacion, ProductoROPORef, [Dosis, UnidadDosis], Plaga,
      [Equipo?, Aplicador?, Hora?], ParcelaRef

    The applicator lives in cue's database, not in the record, so Aplicador is
    not emitted here. This XML path is to be replaced by the SIEX REST+JSON client.
    """
    children: List[str] = []

    fecha = _get_ngsi_value(treatment.get('dt', ''))
    if fecha:
        children.append(_text('FechaAplicacion', str(fecha)))
    registro = _official_part(treatment.get('subtype'), 'code')
    if registro:
        children.append(_text('ProductoROPORef', str(registro)))

    dosis = _get_ngsi_value(treatment.get('dose', ''))
    if dosis not in (None, ''):
        children.append(_text('Dosis', str(dosis)))
        unidad = _get_ngsi_value(treatment.get('measure', ''))
        if unidad:
            children.append(_text('UnidadDosis', str(unidad)))

    plaga = _get_ngsi_value(treatment.get('infection', ''))
    if plaga:
        children.append(_text('Plaga', str(plaga)))

    machines = _get_ngsi_value(treatment.get('machine', []))
    if isinstance(machines, dict):
        machines = [machines]  # the broker returns a one-item list as the bare object
    if isinstance(machines, list) and machines and isinstance(machines[0], dict):
        equipo = machines[0].get('idmachine') or machines[0].get('id')
        if equipo:
            children.append(_text('Equipo', str(equipo)))

    # ParcelaRef -- last in XSD sequence
    parcela_urn = _record_parcel(treatment)
    if parcela_urn:
        children.append(_text('ParcelaRef', str(parcela_urn)))

    return _element('TratamientoFitosanitario', children)


def build_fertilization_xml(fertilization: dict) -> str:
    """Build XML for an AgriFertilize record (official Smart Data Models attributes).

    XSD sequence (FertilizacionType):
      FechaAplicacion, TipoFertilizante, DosisKGHA,
      [ContenidoNPCT?, ContenidoPPCT?], ParcelaRef

    Nutrient content is not stored on the record (it comes from the product
    master), so the optional content elements are not emitted. This XML path is
    to be replaced by the SIEX REST+JSON client.
    """
    children: List[str] = []

    fecha = _get_ngsi_value(fertilization.get('inidate', ''))
    if fecha:
        children.append(_text('FechaAplicacion', str(fecha)))
    tipo = _official_part(fertilization.get('subtype'), 'name')
    if tipo:
        children.append(_text('TipoFertilizante', str(tipo)))

    dosis = _get_ngsi_value(fertilization.get('dose', ''))
    if dosis not in (None, ''):
        children.append(_text('DosisKGHA', str(dosis)))

    # ParcelaRef -- last in XSD sequence
    parcela_urn = _record_parcel(fertilization)
    if parcela_urn:
        children.append(_text('ParcelaRef', str(parcela_urn)))

    return _element('AplicacionFertilizante', children)


# ---------------------------------------------------------------------------
# Main serialization entry point
# ---------------------------------------------------------------------------

def serialize_explotacion_to_xml(
    farm: dict,
    parcelas: List[dict],
    enclosures: List[dict],
    treatments: List[dict],
    fertilizations: List[dict],
    payload_type: str = 'Alta',
    original_trace_id: Optional[str] = None,
    motivo_anulacion: Optional[str] = None,
    nif_titular: Optional[str] = None,
) -> str:
    """Serialize a complete explotacion into a SIEX-compliant XML document.

    Builds the full XML tree from entity data:
      1. Cabecera (header -- NIF, REGEPA, operation type, date)
      2. Explotacion (farm info + parcels + enclosures)
      3. Actividades (treatments + fertilizations)

    Supports three payload types:
      - 'Alta': new submission (no reference required)
      - 'Modificacion': amendment (original_trace_id required)
      - 'Anulacion': cancellation (original_trace_id + motivo_anulacion required)

    Args:
        farm: AgriFarm entity dict from NGSI-LD
        parcelas: List of AgriParcel entity dicts
        enclosures: List of SigpacEnclosure entity dicts
        treatments: List of AgriPhytosanitary record dicts
        fertilizations: List of AgriFertilize entity dicts
        payload_type: 'Alta', 'Modificacion', or 'Anulacion'
        original_trace_id: csv_trace_id of the original submission (required for
            Modificacion and Anulacion)
        motivo_anulacion: Reason for cancellation (required for Anulacion)

    Returns:
        XML string

    Raises:
        ValueError: If required parameters are missing for the payload type
    """
    # Validate required parameters
    if payload_type in ('Modificacion', 'Anulacion') and not original_trace_id:
        raise ValueError(
            f'original_trace_id is required for payload type "{payload_type}"'
        )
    if payload_type == 'Anulacion' and not motivo_anulacion:
        raise ValueError(
            'motivo_anulacion is required for payload type "Anulacion"'
        )

    # -----------------------------------------------------------------------
    # 1. Cabecera (Header) -- XSD sequence: NIFTitular, CIFEntidadHabilitada?,
    #    REGEPA, TipoOperacion, FechaEnvio, [ReferenciaEnvioOriginal],
    #    [MotivoAnulacion]
    # -----------------------------------------------------------------------
    cabecera_children: List[str] = []

    # NIFTitular: the holder's NIF from CUE's holder table (PND-773), never from an entity id.
    cabecera_children.append(_text('NIFTitular', nif_titular or ''))

    # CIFEntidadHabilitada (optional)
    cif = _get_ngsi_value(farm.get('cifEntidadHabilitada', ''))
    if cif:
        cabecera_children.append(_text('CIFEntidadHabilitada', str(cif)))

    # REGEPA (always present for an active farm)
    regepa = _get_ngsi_value(farm.get('regepa', ''))
    if regepa:
        cabecera_children.append(_text('REGEPA', str(regepa)))
    else:
        cabecera_children.append(_text('REGEPA', ''))

    cabecera_children.append(_text('TipoOperacion', payload_type))
    cabecera_children.append(_text('FechaEnvio', date.today().isoformat()))

    # ReferenciaEnvioOriginal (Modificacion / Anulacion only)
    if original_trace_id:
        cabecera_children.append(_text('ReferenciaEnvioOriginal', original_trace_id))

    # MotivoAnulacion (Anulacion only)
    if motivo_anulacion:
        cabecera_children.append(_text('MotivoAnulacion', motivo_anulacion))

    cabecera = _element('Cabecera', cabecera_children)

    # -----------------------------------------------------------------------
    # 2. Explotacion (Farm) -- XSD sequence: Nombre, Municipio, Provincia,
    #    Parcelas?
    # -----------------------------------------------------------------------
    farm_children: List[str] = []

    # Nombre
    farm_name = _get_ngsi_value(farm.get('name', ''))
    farm_children.append(_text('Nombre', str(farm_name) if farm_name else ''))

    # Municipio from address.addressLocality
    addr = _get_ngsi_value(farm.get('address', {}))
    if isinstance(addr, dict):
        farm_children.append(
            _text('Municipio', str(addr.get('addressLocality', '')))
        )
        farm_children.append(
            _text('Provincia', str(addr.get('addressRegion', '')))
        )
    else:
        farm_children.append(_text('Municipio', str(addr) if addr else ''))
        farm_children.append(_text('Provincia', ''))

    # Parcelas (optional, after Provincia)
    if parcelas:
        parcelas_xml: List[str] = []
        for parcela in parcelas:
            parcela_children = _map_fields(parcela, FIELD_MAP_PARCEL)

            # Recintos for this parcel -- after SistemaRiego
            parcela_enclosures = _match_enclosures_to_parcel(parcela, enclosures)
            if parcela_enclosures:
                recintos_xml = [build_enclosure_xml(e) for e in parcela_enclosures]
                parcela_children.append(_element('Recintos', recintos_xml))

            parcelas_xml.append(_element('Parcela', parcela_children))

        farm_children.append(_element('Parcelas', parcelas_xml))

    explotacion = _element('Explotacion', farm_children)

    # -----------------------------------------------------------------------
    # 3. Actividades (Activities) -- optional
    #    Contains TratamientoFitosanitario* and AplicacionFertilizante*
    # -----------------------------------------------------------------------
    actividades_children: List[str] = []
    for t in treatments:
        actividades_children.append(build_treatment_xml(t))
    for f in fertilizations:
        actividades_children.append(build_fertilization_xml(f))

    if actividades_children:
        actividades = _element('Actividades', actividades_children)
    else:
        actividades = ''

    # -----------------------------------------------------------------------
    # 4. Root element
    # -----------------------------------------------------------------------
    root_name = {
        'Alta': 'SolicitudAlta',
        'Modificacion': 'SolicitudModificacion',
        'Anulacion': 'SolicitudAnulacion',
    }.get(payload_type, 'SolicitudAlta')

    xml_parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<{root_name} version="3.11.4">',
        cabecera,
        explotacion,
        actividades,
        f'</{root_name}>',
    ]

    return '\n'.join(p for p in xml_parts if p)


# ---------------------------------------------------------------------------
# Enclosure-to-parcel matching
# ---------------------------------------------------------------------------

def _match_enclosures_to_parcel(parcel: dict, enclosures: List[dict]) -> List[dict]:
    """Match SIGPAC enclosures to their parent parcel.

    Enclosures resolved via AgriCropDeclaration carry '_parcel_uri' (injected by
    the API graph traversal) or a direct 'hasAgriParcel' relationship. When any
    enclosure carries parcel linkage, only enclosures matching this parcel's ID
    are returned. Unlinked enclosures (legacy unit-test fixtures) fall back to
    returning all enclosures.
    """
    parcel_id = parcel.get('id', '')
    linked = [
        e for e in enclosures
        if isinstance(e, dict) and (e.get('_parcel_uri') or e.get('hasAgriParcel'))
    ]
    if not linked:
        return enclosures
    matched = []
    for e in enclosures:
        if not isinstance(e, dict):
            continue
        owner = e.get('_parcel_uri') or _get_ngsi_value(e.get('hasAgriParcel', ''))
        if owner and parcel_id and owner == parcel_id:
            matched.append(e)
    return matched


# ---------------------------------------------------------------------------
# Convenience wrapper
# ---------------------------------------------------------------------------

def build_full_xml_from_entity_graph(
    farm: dict,
    parcelas: List[dict],
    enclosures: List[dict],
    treatments: List[dict],
    fertilizations: List[dict],
    payload_type: str = 'Alta',
    original_trace_id: Optional[str] = None,
    motivo_anulacion: Optional[str] = None,
    validate: bool = False,
) -> str:
    """Build and optionally validate a SIEX XML document from NGSI-LD entities.

    Convenience wrapper over serialize_explotacion_to_xml() that adds
    optional XSD validation before returning.

    Args:
        Same as serialize_explotacion_to_xml() plus:
        validate: If True, validate against XSD before returning

    Returns:
        XML string

    Raises:
        ValueError: If validation is enabled and the XML does not validate
    """
    xml_str = serialize_explotacion_to_xml(
        farm=farm,
        parcelas=parcelas,
        enclosures=enclosures,
        treatments=treatments,
        fertilizations=fertilizations,
        payload_type=payload_type,
        original_trace_id=original_trace_id,
        motivo_anulacion=motivo_anulacion,
    )

    if validate:
        valid, error = validate_against_xsd(xml_str, payload_type)
        if not valid:
            raise ValueError(
                f'XML validation failed for {payload_type}: {error}'
            )

    return xml_str


# ---------------------------------------------------------------------------
# XSD validation
# ---------------------------------------------------------------------------

def validate_against_xsd(xml_str: str, payload_type: str = 'Alta') -> tuple:
    """Validate an XML string against the corresponding FEGA XSD schema.

    Loads the XSD schema for the given payload type and validates the
    XML document against it.

    Args:
        xml_str: XML document string
        payload_type: 'Alta', 'Modificacion', or 'Anulacion'

    Returns:
        Tuple of (is_valid: bool, error_message: str)
    """
    xsd_file = os.path.join(XSD_DIR, f'siex_{payload_type.lower()}.xsd')
    if not os.path.exists(xsd_file):
        return False, f'XSD schema not found: {xsd_file}'

    try:
        schema = xmlschema.XMLSchema(xsd_file)
        schema.validate(xml_str)
        return True, ''
    except xmlschema.XMLSchemaValidationError as e:
        return False, str(e)
    except Exception as e:
        return False, f'Validation error: {e}'
