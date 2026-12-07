"""Synthetic MAPA registry exports, in the real envelope and field names (no real products)."""

import json

WHEAT = '0102020100000000'          # Trigo
WINTER_CEREALS = '0102020000000000'  # Cereales de invierno / primavera (group of wheat)
GARLIC = '0103010201000000'


def envelope(content, fecha, tipo=None) -> bytes:
    """MAPA answers a JSON string holding {"Contenido": "<json>", "Fecha": ...}."""
    outer = {'Contenido': json.dumps(content, ensure_ascii=False), 'Fecha': fecha}
    if tipo:
        outer = {'Id': 1, 'Tipo': tipo, **outer}
    return json.dumps(json.dumps(outer, ensure_ascii=False)).encode()


def uso(code=WHEAT, cultivo='Trigo', agente='Caracoles', dmin=11.5, dmax=11.5, unidad='Kg/ha', plazo='60',
        aplicaciones='2', **extra):
    return {'CodigoCultivo': code, 'Cultivo': cultivo, 'CodigoAgente': '7.2', 'Agente': agente,
            'Dosis_Min': dmin, 'Dosis_Max': dmax, 'Unidad Medida dosis': unidad, 'Plazo Seguridad': plazo,
            'Volumen Caldo': 'NA', 'Aplicaciones': aplicaciones, 'IntervaloAplicaciones': '7 días',
            'Bbch': '', 'CondicionamientoEspecifico': ' BBCH 00-29.', 'TipoUsuario': '', 'Ambito': '',
            'SistemaCultivo': '', 'MetodoAplicacion': '', 'Volumen_Min': 0.0, 'VolumenMax': 0.0,
            'Unidades Volumen': '', **extra}


def cex_product(num, nombre, usos, estado='Vigente', cancel='', limite=''):
    return {'DATOSPRODUCTO': {'IdProducto': abs(hash(num)) % 100000, 'Num_Registro': num, 'Nombre': nombre,
                              'Titular': 'Titular A', 'Fabricante': 'Fab A', 'Fabrica': 'Fab A',
                              'Formulado': 'SUSTANCIA X 3% [GB] P/P', 'Fecha_Registro': '2020-03-30T00:00:00',
                              'Estado': estado, 'Fecha_Caducidad': '2028/10/15', 'Fecha_Cancelacion': cancel,
                              'Fecha_LimiteVenta': limite, 'Condicionamiento': ''},
            'OTRASDENOMINACIONES': [], 'OTROSNOMBRES': [],
            'COMPOSICION': [{'Nombre Sustancia': 'SUSTANCIA X', 'NombreUE': 'X', 'Concentracion': 3.0,
                             'DescripcionNota': '%'}],
            'USOS': usos}


def registry_product(num, nombre, estado='Vigente', limite='', modif='27-08-2026'):
    return {'IdProducto': abs(hash(num)) % 100000, 'NumRegistro': num, 'Nombre': nombre, 'Titular': 'Titular A',
            'Formulado': 'SUSTANCIA X 3% [GB] P/P', 'Estado': estado, 'StrFechaInscripcion': '30-03-2020',
            'StrFechaCaducidad': '15-10-2028', 'StrFechaLimiteVenta': limite, 'StrFechaModificacion': modif}


CROPS = [
    {'NombreComun': 'Cereales de invierno / primavera', 'NombreLatin': None, 'TipoCultivo': 'Vegetal   ',
     'CodigoEppo': 'NNNGS, NNNGS', 'CodigoCultivo': WINTER_CEREALS},
    {'NombreComun': 'Trigo', 'NombreLatin': 'Triticum spp.', 'TipoCultivo': 'Vegetal   ',
     'CodigoEppo': 'TRZAX, TRZDU', 'CodigoCultivo': WHEAT},
    {'NombreComun': 'Ajo', 'NombreLatin': 'Allium sativum', 'TipoCultivo': 'Vegetal   ',
     'CodigoEppo': 'only ornamental species.', 'CodigoCultivo': GARLIC},
]


def exports(fecha='2026-12-04T00:00:00', cex=None, registry=None, crops=None) -> dict:
    """The three raw exports: two products with uses (A, B) and an old cancelled one (C)."""
    if cex is None:
        cex = [cex_product('ES-00001', 'PRODUCTO A', [uso(), uso(GARLIC, 'Ajo', plazo='NP')]),
               cex_product('12345', 'PRODUCTO B', [uso(WINTER_CEREALS, 'Cereales de invierno / primavera',
                                                       'Dicotiledóneas', 1.25, 0.0, 'l/ha', 'NO PROCEDE')])]
    if registry is None:
        registry = [registry_product('ES-00001', 'PRODUCTO A'), registry_product('12345', 'PRODUCTO B'),
                    registry_product('11111', 'PRODUCTO C', 'Cancelado', limite='30-04-2018')]
    return {'autorizados': envelope({'Productos': cex}, fecha, 'CEX'),
            'productos': envelope(registry, '2026-12-06T11:37:57.0371856+01:00'),
            'cultivos': envelope(CROPS if crops is None else crops, '2026-12-06T11:38:27.459388+01:00')}


SMALL = {'min_vigentes': 1, 'min_usos': 1, 'min_cultivos': 1}
