import logging
from datetime import date

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import formatLang

from .commission_parameter import COMMISSION_CONCEPTS
from .commission_state import COMMISSION_STATES, COMMISSION_STATE_HELP

_logger = logging.getLogger(__name__)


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
        # Sumar porcentajes en el pie de un grupo no significa nada: el «298»
        # que salía era la suma de los porcentajes de 46 comisiones. La media
        # tampoco serviría, porque habría que ponderarla por la base.
        aggregator=None,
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

    # El cliente por el que cuenta esta comisión: el final si la factura lo
    # indica, y el de la factura si no. Almacenado para poder agrupar por él
    # en el reporte sin atravesar la factura en cada fila.
    end_customer_id = fields.Many2one(
        comodel_name='res.partner',
        string='Cliente final',
        related='invoice_id.commission_client_id',
        store=True,
        index=True,
        help="A quién se le prestó el servicio. En las facturas a un "
             "integrador no es el mismo que el cliente de la factura.")

    client_year = fields.Integer(
        string='Año del Cliente',
        related='invoice_id.commission_client_year',
        store=True,
        aggregator=None,
        help="Años cumplidos de relación con el cliente cuando se emitió la "
             "factura.")

    param_alert = fields.Char(
        string='Aviso',
        compute='_compute_param_alert',
        help="Avisa, sin impedir nada, cuando los parámetros elegidos no "
             "encajan con el año de relación del cliente.")

    param_rate_preview = fields.Char(
        string='Tarifa a aplicar',
        compute='_compute_param_rate_preview',
        help="Qué porcentaje van a aplicar los parámetros elegidos SOBRE LOS "
             "PRODUCTOS DE ESTA FACTURA y para el departamento de esta "
             "persona.\n\n"
             "Es más preciso que la tarifa que acompaña al nombre del "
             "parámetro: esa son todas las que tiene, y esta es la que de "
             "verdad va a salir aquí. Se ve antes de pulsar Compute.")

    @api.depends('params_ids', 'employee_id',
                 'invoice_id.invoice_line_ids.product_id')
    def _compute_param_rate_preview(self):
        """La tarifa que de verdad se va a aplicar en esta factura.

        El nombre del parámetro lleva detrás todas sus tarifas, que puede ser
        más de una —«Licenciamiento Software - Año 1» aplica 1%, 2% o 5% según
        el producto—. Aquí se acota a los productos de esta factura y al
        departamento de esta persona, que es lo único que va a contar cuando
        se calcule.
        """
        Regla = self.env['product.commission.line'].sudo()
        for line in self:
            if not line.params_ids:
                line.param_rate_preview = False
                continue
            plantillas = line.invoice_id.invoice_line_ids.product_id.product_tmpl_id
            compania = line.invoice_id.company_id
            partes = []
            for parametro in line.params_ids:
                reglas = Regla.search([
                    ('parameter_id', '=', parametro.id),
                    ('product_tmpl_id', 'in', plantillas.ids),
                    ('department_id', '=', line.employee_id.department_id.id),
                ]).filtered(lambda r: not r.company_id or r.company_id == compania)
                if not reglas:
                    partes.append("%s: sin tarifa aquí" % parametro.name)
                    continue
                tarifas = sorted({
                    "monto fijo" if r.calculation_method == 'fixed'
                    else ("%g" % (r.percentage or 0)).replace('.', ',') + "%"
                    for r in reglas
                })
                partes.append("%s: %s" % (parametro.name, " · ".join(tarifas)))
            line.param_rate_preview = " | ".join(partes) or False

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
        # Sumar números de orden en el pie de un grupo no significa nada: el
        # «37» que salía era la suma de las secuencias de las 14 facturas.
        aggregator=None,
        help="Número de orden de la factura entre las de licenciamiento de "
             "su cliente.")

    # ------------------------------------------------------------------
    # Qué conceptos se pueden elegir
    # ------------------------------------------------------------------

    @api.depends('invoice_id', 'employee_id')
    def _compute_available_param_ids(self):
        """Acota los conceptos a los que de verdad pueden pagar algo.

        El módulo original ya filtra por el departamento del empleado y por los
        productos de la factura. Le falta la compañía: un producto de otra
        compañía nunca va a comisionar en esta factura, así que ofrecer sus
        tarifas solo lleva a elegir un concepto que acaba calculando cero.

        Un producto sin compañía asignada vale para todas, que es el caso
        habitual del catálogo.
        """
        super()._compute_available_param_ids()
        for record in self:
            if not record.available_param_ids:
                continue
            compania = record.invoice_id.company_id
            aplicables = record.available_param_ids.browse()
            for inv_line in record.invoice_id.invoice_line_ids.filtered(
                    lambda l: l.product_id):
                plantilla = inv_line.product_id.product_tmpl_id
                reglas = plantilla.commission_line_ids.filtered(
                    lambda r: (
                        r.department_id == record.employee_id.department_id
                        and (not r.company_id or r.company_id == compania)
                    ))
                aplicables |= reglas.parameter_id
            record.available_param_ids = aplicables

    def _historial_de_parametros(self):
        """Con qué parámetro se le venía facturando cada producto a cada cliente.

        Devuelve {(cliente, producto): {parámetro: veces}}, en una sola
        consulta para todo el lote: preguntarlo fila a fila serían cientos de
        búsquedas en una lista de comisiones.

        Se mira el cliente a efectos de comisión —el final si lo hay— porque es
        el que define la relación comercial, y se excluyen las de Borrador, que
        todavía no son nada.
        """
        clientes = self.mapped('invoice_id.commission_client_id').ids
        if not clientes:
            return {}
        self.env.cr.execute(
            """
            SELECT m.commission_client_id, d.product_id, d.parameter_id,
                   COUNT(*)
              FROM invoice_commission_detail d
              JOIN invoice_commission_line l ON l.id = d.commission_line_id
              JOIN account_move m ON m.id = l.invoice_id
             WHERE m.commission_client_id IN %s
               AND d.product_id IS NOT NULL
               AND d.parameter_id IS NOT NULL
               AND l.state <> 'draft'
          GROUP BY 1, 2, 3
            """,
            (tuple(clientes),),
        )
        historial = {}
        for cliente, producto, parametro, veces in self.env.cr.fetchall():
            historial.setdefault((cliente, producto), {})[parametro] = veces
        return historial

    @api.depends('params_ids', 'available_param_ids', 'client_year', 'state',
                 'detail_ids.base_amount', 'detail_ids.parameter_id',
                 'invoice_id.invoice_line_ids.analytic_distribution')
    def _compute_param_alert(self):
        """Contrasta los parámetros elegidos con el año del cliente.

        Todo esto solo entra en juego si alguien ha rellenado la condición de
        año en los parámetros. Mientras estén a 0, ni avisa ni sugiere: el
        módulo se comporta exactamente como antes.
        """
        # Lo que es igual para todo el lote se calcula una vez: en una lista de
        # 500 comisiones, preguntarlo por fila serían mil búsquedas.
        Parameter = self.env['commission.parameter']
        conceptos_margen = Parameter._margin_concepts()
        plantillas_margen = self.env['product.commission.line'].search(
            [('parameter_id', 'in', conceptos_margen.ids)]).product_tmpl_id

        # El histórico cuesta una consulta; en un listado largo no compensa y
        # el resto de avisos siguen saliendo igual.
        historial = self._historial_de_parametros() if len(self) <= 400 else {}

        for line in self:
            year = line.client_year
            con_condicion = line.params_ids.filtered(
                lambda p: p.has_year_condition())

            avisos = []

            # Comisión que sale del margen sobre una factura sin proyecto: se
            # calculó sobre la venta entera, como si no hubiera costado nada.
            # Es el caso más traicionero de todos, porque el importe que
            # aparece es perfectamente plausible y nada lo delata.
            del_margen = line.params_ids & conceptos_margen
            if del_margen:
                sin_proyecto = line.invoice_id.invoice_line_ids.filtered(
                    lambda l: l.display_type == 'product'
                    and l.product_id.product_tmpl_id in plantillas_margen
                    and not l.analytic_distribution)
                if sin_proyecto:
                    avisos.append(
                        "Se calculó sobre la venta entera: %s línea(s) de la "
                        "factura no tienen cuenta analítica, así que no hay "
                        "costes del proyecto que restar." % len(sin_proyecto))

                # Tramo elegido contra la utilidad real. La base ya es el
                # margen cuando la regla está en «Margen del Proyecto».
                for concepto in del_margen:
                    tramo = concepto._utility_range()
                    if not tramo:
                        continue
                    base = sum(line.detail_ids.filtered(
                        lambda d: d.parameter_id == concepto).mapped('base_amount'))
                    if not base or tramo[0] <= base < tramo[1]:
                        continue
                    encaja = Parameter._range_for_amount(base, conceptos_margen)
                    avisos.append(
                        "El tramo no encaja: «%s» con una utilidad de %s. Le "
                        "corresponde %s." % (
                            concepto.name,
                            '{:,.2f}'.format(base),
                            '«%s»' % encaja.name if encaja
                            else 'un tramo que no está configurado'))

            # El caso más silencioso de todos: se eligió un parámetro que no
            # tiene ninguna tarifa para el departamento de este empleado en los
            # productos de la factura. El cálculo no encuentra nada que aplicar,
            # la comisión sale en cero y nada lo explica. Pasa con los
            # parámetros duplicados: hay tres «Año 1» casi idénticos y solo
            # algunos están configurados para cada departamento.
            #
            # available_param_ids, que ya calcula el módulo original, es
            # exactamente la lista de parámetros que sí tienen tarifa aquí, así
            # que la comprobación es la diferencia entre lo elegido y eso.
            sin_tarifa = line.params_ids - line.available_param_ids
            if sin_tarifa and line.employee_id:
                avisos.append(
                    "No hay tarifa de %s para estos productos, así que %s no "
                    "suma nada: %s." % (
                        line.department_id.name or 'ese departamento',
                        'ese parámetro' if len(sin_tarifa) == 1 else 'esos parámetros',
                        ', '.join(sin_tarifa.mapped('name'))))

            # El mismo cliente, el mismo producto y dos tarifas distintas.
            #
            # Es el error que costó 1.126.550,65 en la nómina de septiembre de
            # Óscar: a CHALLENGER se le facturó «Licenciamiento Time» tres
            # veces, dos con el parámetro del 10% y una con el del 1%, y nada
            # lo delataba porque el importe resultante es perfectamente
            # plausible. Hay tres parámetros «Año 1» que se diferencian en un
            # espacio y en el porcentaje, así que equivocarse es fácil.
            #
            # No se impide: cambiar de tarifa a un cliente es legítimo. Lo que
            # no es legítimo es hacerlo sin darse cuenta.
            if historial:
                cliente = line.invoice_id.commission_client_id
                discrepancias = []
                for detalle in line.detail_ids:
                    propio = detalle.parameter_id
                    if not propio or not detalle.product_id:
                        continue
                    usos = historial.get((cliente.id, detalle.product_id.id), {})
                    otros = Parameter.browse(
                        [i for i in usos if i != propio.id]
                    ).filtered(lambda p: p.concept == propio.concept)
                    if not otros:
                        continue
                    discrepancias.append(
                        "«%s» se le viene facturando con %s, y aquí lleva "
                        "«%s»" % (
                            detalle.product_id.name,
                            ' y '.join(
                                '«%s» en %s' % (
                                    o.name,
                                    "1 factura" if usos[o.id] == 1
                                    else "%s facturas" % usos[o.id])
                                for o in otros),
                            propio.name))
                for texto in discrepancias[:2]:
                    avisos.append(texto + ". Revise cuál corresponde.")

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
            # Una comisión en Borrador no dice por qué lo está. Si algo de lo
            # anterior lo explica, ya está dicho. Si no, hay dos motivos muy
            # distintos y conviene no confundirlos: una que nunca se calculó no
            # tiene importe, y una que sí lo tiene es que alguien la frenó.
            if line.state == 'draft' and not avisos:
                if line.detail_ids or line.commission_amount:
                    avisos.append(
                        "Está en Borrador con el cálculo hecho: se frenó a "
                        "propósito. Si su concepto no depende del proyecto, la "
                        "operación «Pasar esas comisiones a Borrador» la "
                        "devuelve a su estado normal.")
                else:
                    avisos.append(
                        "Está en Borrador: todavía no se ha calculado. Pulse "
                        "Compute en la factura.")

            line.param_alert = ' '.join(avisos) or False

            # La sugerencia son los parámetros que de verdad tienen tarifa
            # aquí. Si hay condición de año, se acotan a los que corresponden
            # al año del cliente; si no, se ofrecen todos los disponibles, que
            # es lo útil cuando el problema es haber elegido uno sin tarifa.
            disponibles = line.available_param_ids
            if year:
                con_año = disponibles.filtered(lambda p: p.has_year_condition())
                if con_año:
                    disponibles = con_año.filtered(lambda p: p.matches_year(year))
            line.param_suggestion = ', '.join(disponibles.mapped('name')) or False

    payment_months = fields.Integer(
        string="Agrupa cada (meses)",
        compute="_compute_payable_from",
        store=True,
        index=True,
        aggregator=None,
        help="Cada cuántos meses se agrupa el pago de esta comisión, heredado "
        "del concepto. Cero significa que se paga en cuanto se cobre.",
    )

    payable_from = fields.Date(
        string="Pagable desde",
        compute="_compute_payable_from",
        store=True,
        index=True,
        help="Primer día del mes en que esta comisión puede entrar en una "
        "nómina. Si su concepto no agrupa, es la fecha de la propia factura; "
        "si agrupa, el mes siguiente al cierre de su bloque.",
    )

    @api.depends(
        "invoice_date",
        "params_ids.payment_frequency",
        "params_ids.payment_interval",
    )
    def _compute_payable_from(self):
        """Cuándo puede entrar esta comisión en una nómina.

        El bloque lo marca la fecha de la **factura**, no la del cobro: con
        periodicidad trimestral, las facturas de enero a marzo se pagan en
        abril. Que además esté cobrada es condición aparte, y es lo que hace
        que una factura sin cancelar ruede al corte siguiente en lugar de
        pagarse antes de tiempo.

        Los bloques se cuentan desde enero, así que con tres meses caen en
        enero, abril, julio y octubre; con seis, en enero y julio. Si una
        comisión mezcla conceptos con periodicidades distintas manda la más
        larga, que es la que retrasa.
        """
        for line in self:
            meses = max(
                (p._payment_months() for p in line.params_ids), default=0
            )
            line.payment_months = meses

            fecha = line.invoice_date
            if not fecha:
                line.payable_from = False
            elif meses < 2:
                line.payable_from = fecha
            else:
                # Bloque al que pertenece la factura, contando desde enero, y
                # el primer día del mes siguiente a su cierre.
                bloque = (fecha.month - 1) // meses
                mes = (bloque + 1) * meses + 1
                anio = fecha.year + (mes - 1) // 12
                line.payable_from = date(anio, ((mes - 1) % 12) + 1, 1)

    def action_open_invoice(self):
        """Abre la factura de esta comisión.

        En una lista, un campo de relación se pinta como texto plano: aunque
        Odoo lo abra al pincharlo, nada dice que se pueda, y el área de clic es
        el ancho del nombre. Por eso en Recursos Humanos acababan copiando el
        número de factura a mano para buscarla. Un botón con icono lo hace
        evidente y da un blanco cómodo.
        """
        self.ensure_one()
        if not self.invoice_id:
            raise UserError(
                "Esta comisión no tiene factura asociada, así que no hay nada "
                "que abrir.")
        accion = self.invoice_id.get_formview_action()
        # En la ventana principal y no en un diálogo: se viene a corregir la
        # factura, no solo a mirarla.
        accion.update({'target': 'current', 'name': self.invoice_id.name})
        return accion

    @api.onchange('params_ids', 'employee_id')
    def _onchange_params_year(self):
        """Aviso no bloqueante al elegir los parámetros."""
        if self.param_alert:
            return {
                'warning': {
                    'title': "Revise los parámetros",
                    'message': (
                        ("Va a aplicar %s.\n\n" % self.param_rate_preview
                         if self.param_rate_preview else '')
                        + self.param_alert
                        + ("\n\nSugerencia: %s" % self.param_suggestion
                           if self.param_suggestion else '')),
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
