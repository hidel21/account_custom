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
    counts_for_period = fields.Boolean(
        string='Cuenta para el periodo',
        help="Marque las tarifas de licenciamiento. El periodo de una factura "
             "es su número de orden entre las facturas del cliente que llevan "
             "algún producto con una tarifa marcada aquí. Las de hardware, "
             "instalación o soporte no deben contar.")

    # La condición de año no está en el módulo original: allí "Año 1" y
    # "Año 2+" solo se distinguen por el nombre y los elige una persona a mano.
    # Estos dos campos permiten declararlo como dato, para poder avisar y
    # sugerir. Ambos a 0 significa "sin condición", que es como se comporta
    # todo mientras nadie los rellene.
    year_from = fields.Integer(
        string='Desde el año',
        help="Primer año de relación con el cliente en el que aplica este "
             "parámetro. 0 = sin límite inferior.")
    year_to = fields.Integer(
        string='Hasta el año',
        help="Último año de relación en el que aplica. 0 = sin límite "
             "superior, es decir 'de ese año en adelante'.")

    sequence = fields.Integer(string='Secuencia', default=10)
    active = fields.Boolean(
        string='Activo', default=True,
        help="Desmarque para retirar un parámetro del uso sin borrarlo. Los "
             "parámetros archivados siguen visibles en las comisiones "
             "históricas que los referencian.")

    def has_year_condition(self):
        self.ensure_one()
        return bool(self.year_from or self.year_to)

    def matches_year(self, year):
        """¿Aplica este parámetro a un cliente que va por su año ``year``?"""
        self.ensure_one()
        if not year or not self.has_year_condition():
            return True
        if self.year_from and year < self.year_from:
            return False
        if self.year_to and year > self.year_to:
            return False
        return True
