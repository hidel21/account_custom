import logging
import re

_logger = logging.getLogger(__name__)

# Clasificación por palabra clave sobre el nombre del parámetro.
#
# Los parámetros los creó la usuaria a mano desde la interfaz, así que no tienen
# XML ID y no se pueden referenciar desde un fichero de datos. Se clasifican por
# nombre, que además tolera que alguno se haya renombrado.
#
# El orden importa: se aplica la primera regla que casa. "Instalación Hardware"
# debe caer en 'instalacion', no en 'hardware', por eso va antes.
CONCEPT_RULES = [
    ('instalacion', ('instalacion', 'instalación')),
    ('licenciamiento', ('licenciamiento', 'licencia')),
    ('soporte', ('soporte',)),
    ('implementacion', ('implementacion', 'implementación')),
    ('desarrollo', ('desarrollo',)),
    ('licitaciones', ('licitacion', 'licitación', 'licitaciones')),
    ('renting', ('renting', 'alquiler', 'arriendo')),
    ('hardware', ('hardware',)),
    ('software', ('software',)),
]


# Los nombres llevan el año escrito: "Licenciamiento Software - Año 1",
# "Licenciamiento Software - Año 2+". De ahí se propone la condición, que
# después se edita a mano si hace falta.
YEAR_RE = re.compile(r'a[ñn]o\s*(\d+)\s*(\+)?', re.IGNORECASE)


def guess_year_range(name):
    """Devuelve (year_from, year_to) o None si el nombre no dice nada."""
    match = YEAR_RE.search(name or '')
    if not match:
        return None
    year = int(match.group(1))
    abierto = bool(match.group(2))
    return (year, 0 if abierto else year)


def fill_year_conditions(env):
    """Propone la condición de año en los parámetros que aún no la tienen.

    Idempotente: solo toca los que están a 0 en ambos campos, de modo que ni
    una reinstalación ni una actualización pisan lo que la usuaria ajuste.
    """
    parameters = env['commission.parameter'].with_context(
        active_test=False).search([('year_from', '=', 0), ('year_to', '=', 0)])
    tocados = []
    for parameter in parameters:
        rango = guess_year_range(parameter.name)
        if not rango:
            continue
        parameter.year_from, parameter.year_to = rango
        tocados.append('%s → %s-%s' % (
            parameter.name, rango[0], rango[1] or 'en adelante'))

    if tocados:
        _logger.info(
            "account_custom: condición de año propuesta en %s parámetro(s): %s",
            len(tocados), '; '.join(tocados))
    return len(tocados)


def fill_period_flags(env):
    """Marca como «Cuenta para el periodo» las tarifas de licenciamiento.

    Idempotente en el sentido útil: solo actúa si no hay ninguna marcada
    todavía, de modo que una actualización posterior no deshaga los ajustes
    que la usuaria haya hecho.
    """
    Parameter = env['commission.parameter'].with_context(active_test=False)
    if Parameter.search_count([('counts_for_period', '=', True)]):
        return 0

    parameters = Parameter.search([('concept', '=', 'licenciamiento')])
    parameters.counts_for_period = True
    if parameters:
        _logger.info(
            "account_custom: %s tarifa(s) marcadas como «Cuenta para el "
            "periodo»: %s",
            len(parameters), ', '.join(parameters.mapped('name')))
    else:
        _logger.warning(
            "account_custom: no hay ninguna tarifa con concepto "
            "'licenciamiento', así que el periodo quedará sin numerar.")
    return len(parameters)


def _guess_concept(name):
    lowered = (name or '').lower()
    for concept, keywords in CONCEPT_RULES:
        if any(keyword in lowered for keyword in keywords):
            return concept
    return 'otro'


def post_init_hook(env):
    """Asigna un concepto a los parámetros de comisión ya existentes.

    Es idempotente: solo toca los que aún no tienen concepto, de modo que una
    reinstalación no pise las correcciones manuales de la usuaria.
    """
    fill_year_conditions(env)
    fill_period_flags(env)

    parameters = env['commission.parameter'].with_context(
        active_test=False).search([('concept', '=', False)])
    if not parameters:
        return

    classified = {}
    for parameter in parameters:
        concept = _guess_concept(parameter.name)
        parameter.concept = concept
        classified.setdefault(concept, []).append(parameter.name)

    for concept, names in sorted(classified.items()):
        _logger.info(
            "account_custom: %s parámetro(s) clasificados como '%s': %s",
            len(names), concept, ', '.join(names))

    unresolved = classified.get('otro') or []
    if unresolved:
        _logger.warning(
            "account_custom: %s parámetro(s) no se pudieron clasificar y "
            "quedaron como 'Otro'; revíselos en Nómina → Configuración → "
            "Commission Parameters: %s",
            len(unresolved), ', '.join(unresolved))
