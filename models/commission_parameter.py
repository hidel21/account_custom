from odoo import fields, models

# Conceptos de comisión. Se definen aquí porque los referencian tanto
# commission.parameter como invoice.commission.detail.
#
# En el módulo original el concepto y la tarifa conviven en el nombre libre
# ("Hardware Utilidad 0-20M 6%", "Licenciamiento Software- Año 1 10%"), lo que
# impide agrupar o filtrar por tipo de comisión. Este campo lo normaliza sin
# tocar los nombres existentes.
COMMISSION_CONCEPTS = [
    ('hardware', 'Hardware'),
    ('renting', 'Renting'),
    ('software', 'Software'),
    ('licenciamiento', 'Licenciamiento'),
    ('soporte', 'Soporte técnico'),
    ('implementacion', 'Implementación'),
    ('instalacion', 'Instalación de equipos'),
    ('desarrollo', 'Horas de desarrollo'),
    ('licitaciones', 'Licitaciones'),
    ('otro', 'Otro'),
]


class CommissionParameter(models.Model):
    _inherit = 'commission.parameter'
    _order = 'sequence, concept, name'

    concept = fields.Selection(
        selection=COMMISSION_CONCEPTS,
        string='Concepto',
        index=True,
        help="Tipo de comisión al que corresponde este parámetro. Permite "
             "agrupar y filtrar por concepto sin depender del nombre libre.")
    sequence = fields.Integer(string='Secuencia', default=10)
    active = fields.Boolean(
        string='Activo', default=True,
        help="Desmarque para retirar un parámetro del uso sin borrarlo. Los "
             "parámetros archivados siguen visibles en las comisiones "
             "históricas que los referencian.")
