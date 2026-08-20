from odoo import api, fields, models
from odoo.tools.misc import formatLang

from .commission_parameter import COMMISSION_CONCEPTS
from .commission_state import COMMISSION_STATES, COMMISSION_STATE_HELP


class InvoiceCommissionLine(models.Model):
    _inherit = 'invoice.commission.line'

    detail_ids = fields.One2many(
        comodel_name='invoice.commission.detail',
        inverse_name='commission_line_id',
        string='Desglose',
        help="Una fila por concepto, con la base y el porcentaje con los que "
             "se calculó cada parte de la comisión.")

    commission_base = fields.Monetary(
        string='Base Comisión',
        compute='_compute_commission_base',
        store=True,
        currency_field='currency_id',
        help="Suma de las bases del desglose: el importe total sobre el que se "
             "está calculando la comisión.")

    effective_percentage = fields.Float(
        string='% Efectivo',
        compute='_compute_effective_percentage',
        store=True,
        digits=(5, 2),
        help="Comisión dividida entre la base. Cuando la línea agrupa varios "
             "conceptos con tarifas distintas, es el porcentaje medio "
             "resultante; el detalle por concepto está en el desglose.")

    percentage_summary = fields.Char(
        string='Porcentajes',
        compute='_compute_percentage_summary',
        store=True,
        help="Tarifa con la que se calculó cada concepto. Cuando la línea "
             "agrupa varios, el % Efectivo es la media ponderada y aquí están "
             "los porcentajes de los que sale.")

    concept_summary = fields.Char(
        string='Concepto',
        compute='_compute_concept_summary',
        store=True,
        help="Conceptos incluidos en esta línea de comisión.")

    # Se redefine la selección entera, y no con selection_add, porque además
    # de añadir estados hay que cambiar cómo se leen dos de los que ya había:
    # 'calculated' pasa a mostrarse como "Por Cobrar" y 'paid' como
    # "Liquidada". Los valores técnicos no cambian, así que la integración con
    # nómina del módulo original sigue funcionando tal cual.
    state = fields.Selection(
        selection=COMMISSION_STATES,
        string='Estado',
        default='draft',
        required=True,
        copy=False,
        index=True,
        help=COMMISSION_STATE_HELP)

    client_year = fields.Integer(
        string='Año del Cliente',
        related='invoice_id.commission_client_year',
        store=True,
        help="Años cumplidos de relación con el cliente cuando se emitió la "
             "factura.")

    param_alert = fields.Char(
        string='Aviso',
        compute='_compute_param_alert',
        help="Avisa, sin impedir nada, cuando los parámetros elegidos no "
             "encajan con el año de relación del cliente.")

    param_suggestion = fields.Char(
        string='Sugerencia',
        compute='_compute_param_alert',
        help="Parámetros con condición de año que sí corresponden a este "
             "cliente. Es una sugerencia: la elección sigue siendo manual.")

    commission_period_name = fields.Char(
        string='Periodo',
        related='invoice_id.commission_period_name',
        store=True,
        index=True,
        help="Mes y año de la factura a la que corresponde la comisión.")

    commission_sequence = fields.Integer(
        string='Secuencia',
        related='invoice_id.commission_sequence',
        store=True,
        index=True,
        help="Número de orden de la factura entre las de licenciamiento de "
             "su cliente.")

    @api.depends('params_ids', 'available_param_ids', 'client_year')
    def _compute_param_alert(self):
        """Contrasta los parámetros elegidos con el año del cliente.

        Todo esto solo entra en juego si alguien ha rellenado la condición de
        año en los parámetros. Mientras estén a 0, ni avisa ni sugiere: el
        módulo se comporta exactamente como antes.
        """
        for line in self:
            year = line.client_year
            con_condicion = line.params_ids.filtered(
                lambda p: p.has_year_condition())

            avisos = []
            if len(con_condicion) > 1:
                # Es el caso real detectado: las reglas no se excluyen, se
                # suman, así que marcar los dos paga la suma de ambos.
                avisos.append(
                    "Hay %s parámetros con condición de año elegidos a la vez "
                    "(%s); sus comisiones se suman." % (
                        len(con_condicion),
                        ', '.join(con_condicion.mapped('name'))))
            if year:
                fuera = con_condicion.filtered(lambda p: not p.matches_year(year))
                if fuera:
                    avisos.append(
                        "El cliente va por su año %s y no corresponde: %s." % (
                            year, ', '.join(fuera.mapped('name'))))
            line.param_alert = ' '.join(avisos) or False

            if year and line.available_param_ids:
                aplican = line.available_param_ids.filtered(
                    lambda p: p.has_year_condition() and p.matches_year(year))
                line.param_suggestion = ', '.join(aplican.mapped('name')) or False
            else:
                line.param_suggestion = False

    @api.onchange('params_ids', 'employee_id')
    def _onchange_params_year(self):
        """Aviso no bloqueante al elegir los parámetros."""
        if self.param_alert:
            return {
                'warning': {
                    'title': "Revise los parámetros",
                    'message': self.param_alert + (
                        "\n\nSugerencia: %s" % self.param_suggestion
                        if self.param_suggestion else ''),
                },
            }

    @api.depends('detail_ids.base_amount')
    def _compute_commission_base(self):
        for line in self:
            line.commission_base = sum(line.detail_ids.mapped('base_amount'))

    @api.depends('commission_amount', 'commission_base')
    def _compute_effective_percentage(self):
        for line in self:
            if line.commission_base:
                line.effective_percentage = (
                    line.commission_amount / line.commission_base * 100.0)
            else:
                line.effective_percentage = 0.0

    @api.depends('detail_ids.concept', 'detail_ids.percentage',
                 'detail_ids.calculation_method', 'detail_ids.fixed_amount',
                 'detail_ids.parameter_id')
    def _compute_percentage_summary(self):
        # Se recorre el desglose y no los parámetros: un mismo parámetro tiene
        # tarifas distintas según el producto y el departamento, así que el
        # único porcentaje real es el que quedó registrado al calcular.
        concept_labels = dict(COMMISSION_CONCEPTS)
        for line in self:
            parts = []
            for detail in line.detail_ids:
                label = (concept_labels.get(detail.concept)
                         or detail.parameter_id.name
                         or 'Sin concepto')
                if detail.calculation_method == 'fixed':
                    rate = '%s fijo' % formatLang(self.env, detail.fixed_amount)
                else:
                    rate = '%s%%' % formatLang(self.env, detail.percentage)
                entry = '%s %s' % (label, rate)
                # Se repiten en cuanto hay varios productos del mismo concepto.
                # Dos tarifas distintas para un mismo concepto sí se conservan:
                # es justo lo que delata un parámetro duplicado.
                if entry not in parts:
                    parts.append(entry)
            line.percentage_summary = ', '.join(parts) or False

    @api.depends('detail_ids.concept', 'params_ids')
    def _compute_concept_summary(self):
        # Se usa la constante y no _fields['concept'].selection: al ser un
        # campo relacionado, Odoo expone ahí un callable, no la lista.
        concept_labels = dict(COMMISSION_CONCEPTS)
        for line in self:
            concepts = [c for c in line.detail_ids.mapped('concept') if c]
            if concepts:
                # dict.fromkeys preserva el orden y elimina duplicados
                unique = list(dict.fromkeys(concepts))
                line.concept_summary = ', '.join(
                    concept_labels.get(c, c) for c in unique)
            else:
                # Sin desglose (líneas históricas) se cae a los parámetros,
                # que es lo único que hay.
                line.concept_summary = ', '.join(
                    line.params_ids.mapped('name')) or False
