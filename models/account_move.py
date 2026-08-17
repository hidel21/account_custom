from odoo import api, fields, models

# Clave con la que se pasa el acumulador de detalle a través del contexto.
#
# No se puede usar un atributo de instancia sobre el recordset: BaseModel
# declara __slots__ = ['env', '_ids', '_prefetch_ids'], así que cualquier
# atributo suelto lanzaría AttributeError. El contexto sí propaga a todas las
# llamadas anidadas de compute_commision_invoice, que se hacen todas sobre el
# mismo self.
DETAIL_SINK = 'commission_detail_sink'


class AccountMove(models.Model):
    _inherit = 'account.move'

    commission_period_month = fields.Selection(
        selection=lambda self: self.env['invoice.commission.line']._period_month_selection(),
        string='Mes Periodo Comisión',
        copy=False,
        help="Mes que se liquida a los vendedores por esta factura. Se usa "
             "sobre todo en licenciamiento, donde el periodo facturado no "
             "coincide con la fecha de emisión.")

    commission_period_year = fields.Integer(
        string='Año Periodo Comisión',
        copy=False)

    # El desglose de todas las líneas de comisión de la factura, en plano.
    # Se apoya en que invoice.commission.detail.invoice_id es un related
    # almacenado, lo que permite recorrerlo como One2many desde la factura.
    commission_detail_ids = fields.One2many(
        comodel_name='invoice.commission.detail',
        inverse_name='invoice_id',
        string='Desglose de Comisiones',
        readonly=True,
        help="Una fila por empleado y concepto, con la base y el porcentaje "
             "con los que se calculó cada comisión.")

    # ------------------------------------------------------------------
    # Propagación del periodo
    # ------------------------------------------------------------------

    def write(self, vals):
        """Propaga el periodo a las líneas de comisión ya existentes.

        El periodo se rellena a mano y a menudo después de haber calculado, así
        que no basta con asignarlo durante el cálculo.
        """
        res = super().write(vals)

        # Solo se propagan las claves realmente presentes, para no borrar el
        # año al cambiar únicamente el mes.
        field_map = {
            'commission_period_month': 'period_month',
            'commission_period_year': 'period_year',
        }
        line_vals = {
            line_field: vals[move_field]
            for move_field, line_field in field_map.items()
            if move_field in vals
        }
        if line_vals:
            # Las comisiones ya pagadas no se tocan: cambiarles el periodo
            # falsearía la nómina en la que se liquidaron.
            lines = self.commission_line_ids.filtered(lambda l: l.state != 'paid')
            if lines:
                lines.write(line_vals)
        return res

    # ------------------------------------------------------------------
    # Cálculo con captura del desglose
    # ------------------------------------------------------------------

    def compute_commision_invoice(self):
        """Siembra el acumulador y delega en el cálculo original."""
        self.ensure_one()
        sink = []
        return super(
            AccountMove, self.with_context(**{DETAIL_SINK: sink})
        ).compute_commision_invoice()

    def _distribute_commission(self, commission_amount, rule, line_commissions, inv_line):
        """Reparte la comisión (lógica original) y anota el desglose.

        El reparto en sí lo sigue haciendo el módulo original: aquí solo se
        replica el filtro de elegibilidad para saber a qué empleados les tocó y
        con qué base, que es lo único que el cálculo original no conserva.
        """
        res = super()._distribute_commission(
            commission_amount, rule, line_commissions, inv_line)

        sink = self.env.context.get(DETAIL_SINK)
        if sink is None:
            # Llamada fuera de compute_commision_invoice: nada que anotar.
            return res

        # Mismo criterio que el original: departamento del empleado, parámetro
        # seleccionado y línea de factura no excluida.
        eligible_lines = self.commission_line_ids.filtered(
            lambda emp: (
                emp.employee_id.department_id == rule.department_id
                and rule.parameter_id in emp.params_ids
                and (not emp.commisionable_line_ids
                     or inv_line in emp.commisionable_line_ids)
            )
        )
        if not eligible_lines:
            return res

        base_amount = self._calculate_base_amount(inv_line, rule)
        divisor = len(eligible_lines) if rule.employee_divisible else 1

        # Base e importe se dividen con el mismo criterio, de modo que
        # base × % siga cuadrando con el importe en cada fila del desglose.
        base_share = base_amount / divisor
        amount_share = commission_amount / divisor

        for emp_line in eligible_lines:
            sink.append({
                'commission_line_id': emp_line.id,
                'move_line_id': inv_line.id,
                'parameter_id': rule.parameter_id.id,
                'application_method': rule.application_method,
                'calculation_method': rule.calculation_method,
                'base_amount': base_share,
                'percentage': (
                    rule.percentage if rule.calculation_method == 'percentage' else 0.0),
                'fixed_amount': (
                    rule.fixed_amount if rule.calculation_method == 'fixed' else 0.0),
                'amount': amount_share,
                'employee_divisible': rule.employee_divisible,
            })

        return res

    def _update_commission_lines(self, line_commissions):
        """Escribe los importes (lógica original) y regenera el desglose."""
        res = super()._update_commission_lines(line_commissions)

        sink = self.env.context.get(DETAIL_SINK)
        if sink is None:
            return res

        # El desglose se regenera entero en cada cálculo: recalcular es
        # idempotente y así no quedan filas de un cálculo anterior.
        self.commission_line_ids.detail_ids.unlink()
        if sink:
            self.env['invoice.commission.detail'].create(sink)

        # El periodo de la factura se propaga a las líneas recién calculadas.
        if self.commission_period_month or self.commission_period_year:
            self.commission_line_ids.write({
                'period_month': self.commission_period_month or False,
                'period_year': self.commission_period_year or 0,
            })

        return res
