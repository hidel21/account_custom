import logging

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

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

    commission_period = fields.Integer(
        string='Periodo',
        compute='_compute_client_history',
        store=True,
        index=True,
        copy=False,
        help="Número de orden de esta factura dentro de las de su cliente: 1 "
             "es la primera que se le emitió, 2 la segunda, y así. Es lo que "
             "distingue un licenciamiento de año 1 de una renovación.")

    commission_client_year = fields.Integer(
        string='Año del Cliente',
        compute='_compute_client_history',
        store=True,
        copy=False,
        help="Años cumplidos de relación con el cliente en el momento de esta "
             "factura: 1 durante los doce meses siguientes a su primera "
             "factura, 2 en los doce siguientes, y así. Es el número que "
             "distingue un licenciamiento de año 1 de una renovación.")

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
    # Periodo del cliente
    # ------------------------------------------------------------------

    @api.depends('commercial_partner_id', 'company_id', 'invoice_date',
                 'move_type', 'state')
    def _compute_client_history(self):
        """Posición de la factura y año de relación, en una sola pasada.

        Se agrupa por (compañía, cliente) y se pide una sola vez la lista
        ordenada de sus facturas, de modo que renumerar miles de facturas
        cueste una consulta por cliente y no una por factura.

        Se usa ``sudo`` a propósito: el número debe ser el mismo lo lea quien
        lo lea, y la compañía ya se acota de forma explícita en el dominio.
        """
        grouped = {}
        for move in self:
            # Solo cuentan las facturas de cliente validadas: un borrador
            # todavía no es una factura y una cancelada dejó de serlo. Las
            # que no cuentan se quedan en 0, que se lee como "sin periodo" y
            # no como una posición real.
            if (move.move_type != 'out_invoice'
                    or move.state != 'posted'
                    or not move.commercial_partner_id):
                move.commission_period = 0
                move.commission_client_year = 0
                continue
            key = (move.company_id.id, move.commercial_partner_id.id)
            grouped[key] = grouped.get(key, self.browse()) | move

        for (company_id, partner_id), moves in grouped.items():
            siblings = self.sudo().search(
                [
                    ('company_id', '=', company_id),
                    ('commercial_partner_id', '=', partner_id),
                    ('move_type', '=', 'out_invoice'),
                    ('state', '=', 'posted'),
                ],
                order='invoice_date asc, id asc')
            position = {
                move_id: index
                for index, move_id in enumerate(siblings.ids, start=1)
            }
            primera = siblings[:1].invoice_date
            for move in moves:
                move.commission_period = position.get(move._origin.id, 0)
                if primera and move.invoice_date:
                    move.commission_client_year = relativedelta(
                        move.invoice_date, primera).years + 1
                else:
                    move.commission_client_year = 0

    # ------------------------------------------------------------------
    # Mantenimiento en lote (acciones planificadas, se lanzan a mano)
    # ------------------------------------------------------------------

    @api.model
    def _cron_recompute_commission_periods(self):
        """Renumera el periodo de todas las facturas de cliente.

        Hace falta porque el periodo de una factura depende de sus hermanas:
        al dar de alta una factura con fecha anterior, todas las posteriores
        de ese cliente se desplazan una posición, y eso Odoo no puede
        recalcularlo solo.
        """
        moves = self.sudo().search([('move_type', '=', 'out_invoice')])
        for name in ('commission_period', 'commission_client_year'):
            self.env.add_to_compute(self._fields[name], moves)
        moves.flush_recordset(['commission_period', 'commission_client_year'])
        _logger.info(
            "account_custom: periodo y año de relación renumerados en %s "
            "facturas de cliente.",
            len(moves))
        return len(moves)

    @api.model
    def _cron_recompute_commissions(self, limit=None, only_missing_detail=True):
        """Recalcula comisiones en lote. Pensada para lanzarse a mano.

        Por defecto solo toca las facturas cuya comisión está calculada pero
        **no tiene desglose**, que son las anteriores a este módulo: es la
        puesta al día, no un recálculo general. Con
        ``only_missing_detail=False`` recalcula todas las calculadas.

        Nunca toca una factura con alguna comisión ya **pagada**: cambiarle el
        importe falsearía la nómina en la que se liquidó.

        Ojo: recalcular aplica las tarifas *actuales* del producto, así que un
        importe antiguo puede moverse. Por eso se registra en el log cada
        cambio, con el importe anterior y el nuevo.
        """
        candidates = self.search(
            [('state', '=', 'posted'), ('commission_state', '=', 'calculated')],
            order='invoice_date asc, id asc')

        skipped_paid = processed = failed = 0
        changes = []
        for move in candidates:
            lines = move.commission_line_ids
            if not lines:
                continue
            if any(line.state == 'paid' for line in lines):
                skipped_paid += 1
                continue
            if only_missing_detail and lines.detail_ids:
                continue

            before = {line.id: line.commission_amount for line in lines}
            try:
                # Un savepoint por factura: si una falla, el lote continúa.
                with self.env.cr.savepoint():
                    move.compute_commision_invoice()
            except Exception as err:  # noqa: BLE001 - se registra y se sigue
                failed += 1
                _logger.warning(
                    "account_custom: no se pudo recalcular %s: %s",
                    move.name, err)
                continue

            processed += 1
            for line in move.commission_line_ids:
                previous = before.get(line.id)
                if previous is None:
                    continue
                if move.currency_id.compare_amounts(
                        line.commission_amount, previous) != 0:
                    changes.append((move.name, line.employee_id.name,
                                    previous, line.commission_amount))

            if limit and processed >= limit:
                break

        _logger.info(
            "account_custom: recálculo en lote — %s facturas recalculadas, "
            "%s omitidas por tener comisiones pagadas, %s con error, "
            "%s importes modificados.",
            processed, skipped_paid, failed, len(changes))
        for name, employee, previous, current in changes:
            _logger.warning(
                "account_custom: %s — %s: %s → %s",
                name, employee or '?', previous, current)

        return {
            'processed': processed,
            'skipped_paid': skipped_paid,
            'failed': failed,
            'changes': changes,
        }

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

        return res
