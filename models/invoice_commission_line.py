from odoo import api, fields, models

from .commission_parameter import COMMISSION_CONCEPTS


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

    concept_summary = fields.Char(
        string='Concepto',
        compute='_compute_concept_summary',
        store=True,
        help="Conceptos incluidos en esta línea de comisión.")

    period_month = fields.Selection(
        selection='_period_month_selection',
        string='Mes Periodo',
        help="Mes que se está liquidando. Relevante sobre todo en "
             "licenciamiento, donde la factura puede cubrir un periodo "
             "distinto del de emisión.")

    period_year = fields.Integer(string='Año Periodo')

    @api.model
    def _period_month_selection(self):
        return [
            ('01', 'Enero'), ('02', 'Febrero'), ('03', 'Marzo'),
            ('04', 'Abril'), ('05', 'Mayo'), ('06', 'Junio'),
            ('07', 'Julio'), ('08', 'Agosto'), ('09', 'Septiembre'),
            ('10', 'Octubre'), ('11', 'Noviembre'), ('12', 'Diciembre'),
        ]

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
