import logging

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
