import logging

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Clave con la que se pasa el acumulador de detalle a través del contexto.
#
# No se puede usar un atributo de instancia sobre el recordset: BaseModel
# declara __slots__ = ['env', '_ids', '_prefetch_ids'], así que cualquier
# atributo suelto lanzaría AttributeError. El contexto sí propaga a todas las
# llamadas anidadas de compute_commision_invoice, que se hacen todas sobre el
# mismo self.
DETAIL_SINK = "commission_detail_sink"


class AccountMove(models.Model):
    _inherit = "account.move"

    # Se renombra para que la barra de estado de la factura hable igual que
    # la columna de sus líneas: dejar "Calculada" arriba y "Por Cobrar"
    # abajo se lee como si fueran cosas distintas.
    commission_state = fields.Selection(
        selection=[
            ("draft", "Borrador"),
            ("calculated", "Por Cobrar"),
            ("paid", "Liquidada"),
        ],
        string="Estado Comisión",
        default="draft",
        copy=False,
        help="Estado del proceso de comisiones de esta factura. Resume el de "
        "sus líneas: pasa a Liquidada cuando todas lo están.",
    )

    commission_period_name = fields.Char(
        string="Periodo",
        compute="_compute_commission_period_name",
        store=True,
        index=True,
        copy=False,
        help="Mes y año de la factura, en formato MM/AAAA. Es el periodo al "
        "que corresponde la comisión.",
    )

    # ------------------------------------------------------------------
    # Cliente final
    # ------------------------------------------------------------------
    # Se factura al integrador porque es quien paga, pero el servicio es de
    # un cliente final concreto. Sin separarlos, todas las facturas de SINERGY
    # son del mismo cliente: salía por el mes 126 de licenciamiento cuando
    # cada uno de sus clientes finales va por el suyo, y la facturación no se
    # podía abrir por cliente final. Acordado el 29-09-2026.

    commission_end_customer_id = fields.Many2one(
        comodel_name="res.partner",
        string="Cliente final",
        index=True,
        tracking=True,
        check_company=False,
        help="Para quién es el servicio que se está facturando.\n\n"
        "En las facturas de un cliente que alguna vez ha facturado por cuenta "
        "de otros es obligatorio responderlo, porque no se puede dar por "
        "supuesto: puede ser para un tercero o para él mismo. Si es para él "
        "mismo, el botón «Es el mismo cliente» lo rellena.\n\n"
        "Es este cliente —y no el intermediario— el que cuenta para el "
        "periodo de licenciamiento y el que agrupa la facturación.",
    )

    commission_direct_customer = fields.Boolean(
        string="Cliente directo",
        copy=False,
        help="El servicio de esta factura es para el propio cliente, no para "
        "un tercero.\n\n"
        "Marcarla es la otra respuesta posible a «Cliente final»: un cliente "
        "que a veces factura por cuenta de otros no siempre lo hace, y hay que "
        "poder decir que esta vez no.",
    )

    commission_partner_is_integrator = fields.Boolean(
        string="El cliente es integrador",
        related="commercial_partner_id.commission_is_integrator",
        help="Técnico: hace obligatorio el cliente final en el formulario.",
    )

    commission_client_id = fields.Many2one(
        comodel_name="res.partner",
        string="Cliente a efectos de comisión",
        compute="_compute_commission_client_id",
        store=True,
        index=True,
        help="Técnico: el cliente final si está indicado y el cliente de la "
        "factura si no. Es el que se usa para numerar y agrupar, de modo que "
        "quien consulta no tenga que mirar dos campos.",
    )

    commission_sequence = fields.Integer(
        string="Secuencia",
        compute="_compute_client_history",
        store=True,
        index=True,
        copy=False,
        help="Número de orden de esta factura entre las facturas de "
        "licenciamiento de su cliente: 1 es la primera que se le emitió, "
        "2 la segunda, y así. Las facturas que no llevan licenciamiento "
        "no cuentan y se quedan en 0.",
    )

    commission_client_year = fields.Integer(
        string="Año del Cliente",
        compute="_compute_client_history",
        store=True,
        copy=False,
        help="Años cumplidos desde la primera factura de licenciamiento del "
        "cliente: 1 durante los doce meses siguientes, 2 en los doce "
        "siguientes, y así. Es el número que distingue un licenciamiento "
        "de año 1 de una renovación.",
    )

    # El desglose de todas las líneas de comisión de la factura, en plano.
    # Se apoya en que invoice.commission.detail.invoice_id es un related
    # almacenado, lo que permite recorrerlo como One2many desde la factura.
    commission_detail_ids = fields.One2many(
        comodel_name="invoice.commission.detail",
        inverse_name="invoice_id",
        string="Desglose de Comisiones",
        readonly=True,
        help="Una fila por empleado y concepto, con la base y el porcentaje "
        "con los que se calculó cada comisión.",
    )

    # ------------------------------------------------------------------
    # Cliente final
    # ------------------------------------------------------------------

    @api.depends(
        "commission_end_customer_id",
        "commission_direct_customer",
        "commercial_partner_id",
    )
    def _compute_commission_client_id(self):
        """Un solo campo que responde «¿de quién es esta factura?».

        Se normaliza al contacto comercial —la empresa, no la sede ni la
        persona— porque es como se cuenta el histórico: dos facturas a dos
        sedes de Crepes & Waffles son del mismo cliente.
        """
        for move in self:
            cliente = move.commission_end_customer_id or move.commercial_partner_id
            move.commission_client_id = cliente.commercial_partner_id or cliente

    @api.onchange("partner_id")
    def _onchange_partner_id_end_customer(self):
        """Limpia el cliente final al cambiar de cliente.

        El cliente final pertenece a la relación con ese cliente concreto.
        Dejarlo puesto al cambiar de cliente es peor que dejarlo vacío: la
        factura saldría contada contra el cliente final del anterior y nadie
        lo notaría. Se limpia siempre, también al duplicar una factura y
        cambiarle el destinatario.
        """
        if self.commission_end_customer_id or self.commission_direct_customer:
            self.commission_end_customer_id = False
            self.commission_direct_customer = False

    def action_end_customer_is_partner(self):
        """Pone el cliente final igual al cliente de la factura.

        Lo usaba un botón que la casilla «Es para el propio cliente» sustituyó:
        un botón de objeto obliga a guardar el borrador antes de poder pulsarlo,
        y con el campo obligatorio vacío el formulario ni siquiera deja llegar
        ahí.

        Se conserva porque la vista anterior sigue en la base mientras Odoo
        valida la nueva, y quitarlo rompe la actualización. Además es un
        ayudante razonable para automatizaciones.
        """
        for move in self:
            move.commission_end_customer_id = move.commercial_partner_id

    @api.onchange("commission_direct_customer")
    def _onchange_commission_direct_customer(self):
        """Las dos respuestas se excluyen: o es para otro, o es para él."""
        if self.commission_direct_customer:
            self.commission_end_customer_id = False

    @api.onchange("commission_end_customer_id")
    def _onchange_commission_end_customer_id(self):
        if self.commission_end_customer_id:
            self.commission_direct_customer = False

    def _check_end_customer(self):
        """Quien ya facturó para terceros no vuelve a hacerlo sin decir para quién.

        Se exige solo a los clientes de los que ya consta que facturan por
        cuenta de otros, que es lo que los distingue. Pedirlo en las 6.800
        facturas directas sería hacer repetir el nombre del cliente en dos
        sitios, y un campo que se rellena por inercia deja de significar nada.
        """
        sin_cliente = self.filtered(
            lambda m: (
                m.move_type in ("out_invoice", "out_refund")
                and m.commercial_partner_id.commission_is_integrator
                and not m.commission_end_customer_id
                and not m.commission_direct_customer
            )
        )
        if not sin_cliente:
            return
        raise UserError(
            "Falta el cliente final en %s.\n\n"
            "De %s ya consta que a veces factura por cuenta de otros, así que "
            "sus facturas tienen que decir para quién es el servicio. No se "
            "está dando por hecho que esta lo sea: se está preguntando.\n\n"
            "Debajo del cliente hay dos formas de responder:\n"
            "  • Si el servicio es para otro, elíjalo en «Cliente final».\n"
            "  • Si es para el propio %s, marque la casilla «Cliente directo»."
            % (
                ", ".join(sin_cliente.mapped(lambda m: m.name or "la factura")),
                ", ".join(set(sin_cliente.mapped("commercial_partner_id.name"))),
                sin_cliente[:1].commercial_partner_id.name,
            )
        )

    def _learn_integrators(self):
        """Un cliente pasa a integrador la primera vez que factura para otro.

        Es la propuesta de Xilean del 30-09-2026, y sustituye a marcarlos por
        adelantado. Configurar la lista a mano tiene un fallo silencioso: un
        integrador nuevo entra sin marcar, el campo no se le pide, sus
        facturas salen sin cliente final y nadie se entera hasta que el conteo
        de meses ya está mal. Nada avisa, porque no hay error: simplemente se
        cuenta mal.

        Deducirlo del propio uso no tiene ese fallo. La primera factura se
        rellena porque quien la emite sabe para quién es; a partir de ahí lo
        exige el sistema. Un integrador nuevo funciona el primer día sin que
        nadie lo dé de alta.

        Se aprende al **contabilizar**, no al teclear: un borrador no es un
        hecho. Y no se desaprende solo —quien facturó para terceros una vez
        puede volver a hacerlo—, pero la casilla se puede desmarcar a mano si
        fue un error.

        Solo cuenta el cliente final **distinto**: una factura que un cliente
        se emite a sí mismo no lo convierte en integrador. Por eso ser
        integrador y ser cliente directo no se excluyen, que es el caso de
        IDEAS CONTROL y de la mayoría de ellos.
        """
        candidatos = self.filtered(
            lambda m: (
                m.move_type in ("out_invoice", "out_refund")
                and m.commission_end_customer_id
                and m.commission_end_customer_id.commercial_partner_id
                != m.commercial_partner_id
            )
        ).commercial_partner_id
        nuevos = candidatos.filtered(lambda p: not p.commission_is_integrator)
        if not nuevos:
            return
        # sudo: quien factura no tiene por qué poder escribir en el contacto,
        # y el dato que se guarda es un hecho de su propia factura.
        nuevos.sudo().write({"commission_is_integrator": True})
        _logger.info(
            "account_custom: %s pasa(n) a integrador al facturar para un "
            "cliente final distinto: %s",
            len(nuevos),
            ", ".join(nuevos.mapped("name")),
        )

    def _post(self, soft=True):
        self._check_end_customer()
        res = super()._post(soft=soft)
        self._learn_integrators()
        return res

    # ------------------------------------------------------------------
    # Periodo del cliente
    # ------------------------------------------------------------------

    @api.depends("invoice_date")
    def _compute_commission_period_name(self):
        for move in self:
            fecha = move.invoice_date
            move.commission_period_name = (
                "%02d/%04d" % (fecha.month, fecha.year) if fecha else False
            )

    @api.model
    def _period_product_templates(self):
        """Productos cuyas facturas cuentan para el periodo.

        Se deducen de las tarifas marcadas como «Cuenta para el periodo», de
        modo que ampliar o reducir lo que cuenta sea marcar una casilla y no
        tocar el cálculo.
        """
        rules = (
            self.env["product.commission.line"]
            .sudo()
            .search([("parameter_id.counts_for_period", "=", True)])
        )
        return rules.product_tmpl_id

    def _period_orphan_accounts(self):
        """Cuentas que identifican el licenciamiento en el histórico migrado.

        Las facturas traídas de otra versión de Odoo llegaron sin producto en
        sus líneas, así que no hay tarifa que reconocer y quedan fuera del
        conteo: el cliente parece nuevo y se le paga el primer año cuando
        lleva cinco.

        La cuenta de ingreso sí sobrevivió a la migración, y mejor que la
        referencia del producto —que en esta base cambió en 686 de los 741
        códigos—. Así que es ella la que rescata esas facturas.

        Se leen de las mismas tarifas que ya deciden qué cuenta para el
        periodo, de modo que ampliar el rescate a otro concepto sea marcar su
        casilla y añadirle la cuenta, sin tocar esto.
        """
        params = (
            self.env["commission.parameter"]
            .sudo()
            .search([("counts_for_period", "=", True)])
        )
        return params.period_account_ids

    @api.depends(
        "commission_client_id",
        "company_id",
        "invoice_date",
        "move_type",
        "state",
        "invoice_line_ids.product_id",
        "invoice_line_ids.account_id",
    )
    def _compute_client_history(self):
        """Posición de la factura y año de relación, en una sola pasada.

        Se agrupa por (compañía, cliente) y se pide una sola vez la lista
        ordenada de sus facturas, de modo que renumerar miles de facturas
        cueste una consulta por cliente y no una por factura.

        Se usa ``sudo`` a propósito: el número debe ser el mismo lo lea quien
        lo lea, y la compañía ya se acota de forma explícita en el dominio.
        """
        templates = self._period_product_templates()
        if not templates:
            _logger.warning(
                "account_custom: ninguna tarifa está marcada como «Cuenta "
                "para el periodo», así que no se puede numerar nada."
            )
            for move in self:
                move.commission_sequence = 0
                move.commission_client_year = 0
            return

        grouped = {}
        for move in self:
            # Solo cuentan las facturas de cliente validadas: un borrador
            # todavía no es una factura y una cancelada dejó de serlo. Las
            # que no cuentan se quedan en 0, que se lee como "sin periodo" y
            # no como una posición real.
            if (
                move.move_type != "out_invoice"
                or move.state != "posted"
                or not move.commission_client_id
            ):
                move.commission_sequence = 0
                move.commission_client_year = 0
                continue
            # Se agrupa por el cliente FINAL, no por el de la factura. En un
            # integrador son cosas distintas: SINERGY tiene una sola ficha y
            # detrás varios clientes finales, cada uno con su propio contrato
            # y su propia cuenta de meses.
            key = (move.company_id.id, move.commission_client_id.id)
            grouped[key] = grouped.get(key, self.browse()) | move

        # Una factura cuenta si lleva un producto con tarifa marcada o si es
        # de las migradas: sin producto y con la cuenta de ingreso declarada.
        # La condición «sin producto» es lo que acota el rescate al histórico
        # huérfano — una factura nueva siempre lleva producto, así que nunca
        # entra por ahí y la regla se apaga sola según se limpien los datos.
        cuenta_producto = (
            "invoice_line_ids.product_id.product_tmpl_id",
            "in",
            templates.ids,
        )
        cuentas = self._period_orphan_accounts()
        if cuentas:
            criterio = [
                "|",
                cuenta_producto,
                (
                    "invoice_line_ids",
                    "any",
                    [("product_id", "=", False), ("account_id", "in", cuentas.ids)],
                ),
            ]
        else:
            criterio = [cuenta_producto]

        for (company_id, partner_id), moves in grouped.items():
            # El histórico puede estar en otra sociedad: si la facturación se
            # trasladó, los clientes vinieron con ella y su antigüedad no
            # empieza de cero. Sin enlace declarado esto es la compañía sola,
            # que es el comportamiento de siempre.
            companias = (
                self.env["res.company"].browse(company_id)._commission_history_group()
            )
            siblings = self.sudo().search(
                [
                    ("company_id", "in", companias.ids),
                    ("commission_client_id", "=", partner_id),
                    ("move_type", "=", "out_invoice"),
                    ("state", "=", "posted"),
                    # Una factura revertida no ocupa posición: se anuló, y lo
                    # que se anula no cuenta como un mes de servicio. Antes sí
                    # contaba, y por eso el periodo se adelantaba —a un cliente
                    # se le decía «mes 3» cuando iba por el 2—. Las canceladas
                    # ya quedaban fuera por el estado.
                    ("payment_state", "!=", "reversed"),
                ]
                + criterio,
                order="invoice_date asc, id asc",
            )
            position = {
                move_id: index for index, move_id in enumerate(siblings.ids, start=1)
            }
            primera = siblings[:1].invoice_date
            for move in moves:
                # Si no está en la lista es que no lleva licenciamiento: no
                # ocupa posición y tampoco tiene año de licencia.
                posicion = position.get(move._origin.id, 0)
                move.commission_sequence = posicion
                if posicion and primera and move.invoice_date:
                    move.commission_client_year = (
                        relativedelta(move.invoice_date, primera).years + 1
                    )
                else:
                    move.commission_client_year = 0

    # ------------------------------------------------------------------
    # Mantenimiento en lote (acciones planificadas, se lanzan a mano)
    # ------------------------------------------------------------------

    @api.model
    def _recompute_stored(self, records, field_names):
        """Fuerza el recálculo de campos almacenados y lo baja a la base."""
        if not records:
            return
        for name in field_names:
            self.env.add_to_compute(records._fields[name], records)
        records.flush_recordset(list(field_names))

    @api.model
    def _cron_recompute_commission_periods(self):
        """Renumera el periodo y el año de todas las facturas de cliente.

        Hace falta porque el periodo de una factura depende de sus hermanas:
        al dar de alta una factura con fecha anterior, todas las posteriores
        de ese cliente se desplazan una posición, y eso Odoo no puede
        recalcularlo solo.

        La línea de comisión y el desglose guardan su **propia copia** de
        estos números para poder agrupar y ordenar el reporte por ellos. Odoo
        marca esas copias para recalcular al escribir el original, pero deja
        las recomputaciones pendientes en memoria: si no se fuerzan aquí, la
        factura queda bien y el reporte sigue enseñando el número viejo.
        """
        moves = self.sudo().search([("move_type", "=", "out_invoice")])
        self._recompute_stored(
            moves,
            ("commission_sequence", "commission_client_year", "commission_period_name"),
        )

        lines = (
            self.env["invoice.commission.line"]
            .sudo()
            .search([("invoice_id", "in", moves.ids)])
        )
        self._recompute_stored(
            lines, ("commission_sequence", "client_year", "commission_period_name")
        )

        details = (
            self.env["invoice.commission.detail"]
            .sudo()
            .search([("commission_line_id", "in", lines.ids)])
        )
        self._recompute_stored(
            details, ("commission_sequence", "commission_period_name")
        )

        self.env.flush_all()
        _logger.info(
            "account_custom: periodo y año de relación renumerados en %s "
            "facturas, %s líneas de comisión y %s filas de desglose.",
            len(moves),
            len(lines),
            len(details),
        )
        return {
            "facturas": len(moves),
            "lineas": len(lines),
            "detalles": len(details),
            "tarifas_marcadas": len(self._period_product_templates()),
            "numeradas": self.env["account.move"].search_count(
                [("commission_sequence", ">", 0)]
            ),
        }

    @api.model
    def _cron_sync_commission_collection(self):
        """Refresca en las comisiones la fecha en que se cobró la factura.

        Esa fecha solo se copia a la línea cuando se pulsa Compute, así que
        una factura cobrada más tarde se queda con la línea en blanco. De ella
        depende la marca «Lista para Pagar» del módulo original, que es la que
        distingue lo que ya se puede llevar a nómina.

        No toca importes ni estados: solo la fecha, y solo en las comisiones
        que aún no se han liquidado.
        """
        lines = (
            self.env["invoice.commission.line"]
            .sudo()
            .search([("state", "=", "calculated")])
        )
        cambiadas = 0
        for line in lines:
            fecha = line.invoice_id.commission_payment_date or False
            if line.payment_date_invoice != fecha:
                line.payment_date_invoice = fecha
                cambiadas += 1
        # Aunque la fecha ya estuviera bien, el estado puede no reflejarla:
        # es el caso de todo lo calculado antes de que existieran los estados.
        self.env.flush_all()

        listas = lines.filtered(lambda l: l.ready_to_pay)
        _logger.info(
            "account_custom: fechas de cobro sincronizadas — %s actualizadas "
            "de %s revisadas; %s quedan listas para pagar.",
            cambiadas,
            len(lines),
            len(listas),
        )
        return {
            "revisadas": len(lines),
            "fechas": cambiadas,
            "listas_para_pagar": len(listas),
        }

    @api.model
    def _cron_draft_commissions_missing_analytic(self, pattern="utilidad"):
        """Devuelve a Borrador las comisiones que todavía no se pueden calcular.

        Una comisión de hardware calculada sobre una línea sin cuenta analítica
        no está mal por poco: está calculada sobre la venta entera, como si el
        proyecto no hubiera costado nada. Dejarla como cobrable es lo
        peligroso, porque nada la distingue de una correcta y acaba liquidándose.

        **Solo se mueve la comisión de quien cobra por un concepto de margen.**
        En la misma factura suele haber conceptos que no dependen de la
        analítica —licenciamiento, instalación, soporte—, y esos salen bien sin
        proyecto: mandarlos a Borrador sería frenarle la comisión a un comercial
        por un dato que no le afecta.

        **Las facturas no se tocan.** Siguen contabilizadas, conciliadas y con su
        numeración electrónica intacta; lo único que vuelve a Borrador es la
        comisión, que es un cálculo interno y se rehace pulsando Compute.

        La acción funciona en los dos sentidos, así que se lanza antes y después
        de corregir la analítica:

        * factura **sin** analítica y comisión calculada → la comisión pasa a
          **Borrador**;
        * factura **con** la analítica ya puesta y comisión en Borrador → se
          **recalcula** y vuelve a su estado normal, ya con la base correcta.

        Nunca toca una comisión liquidada ni cerrada: ese dinero ya salió y
        rehacer el cálculo solo serviría para descuadrar la nómina donde se pagó.
        """
        Parameter = self.env["commission.parameter"]
        Rule = self.env["product.commission.line"]

        concepts = Parameter._margin_concepts(pattern)
        rules = Rule.search([("parameter_id", "in", concepts.ids)])
        templates = rules.product_tmpl_id
        if not templates:
            _logger.info(
                "account_custom: ningún producto comisiona por utilidad ni por "
                "margen. No hay nada que hacer."
            )
            return {"drafted": 0, "recomputed": 0}

        MoveLine = self.env["account.move.line"]
        vendidas = MoveLine.search(
            [
                ("display_type", "=", "product"),
                ("product_id.product_tmpl_id", "in", templates.ids),
                ("move_id.move_type", "=", "out_invoice"),
                ("move_id.state", "=", "posted"),
            ]
        )
        sin_analitica = vendidas.filtered(lambda l: not l.analytic_distribution)
        con_problema = sin_analitica.mapped("move_id")
        resueltas = vendidas.mapped("move_id") - con_problema

        # Solo se toca la comisión de quien cobra por un concepto que necesita
        # el margen. En una misma factura conviven conceptos que no dependen de
        # la analítica —licenciamiento, instalación, soporte—: esos se calculan
        # bien sin proyecto y mandarlos a Borrador sería castigar a un comercial
        # por un dato que no afecta a su comisión.
        def cobra_por_margen(line):
            return bool(line.params_ids & concepts) or any(
                d.application_method == "margin" for d in line.detail_ids
            )

        # --- Ida: las que no se pueden calcular todavía ---
        drafted = []
        for move in con_problema:
            lineas = move.commission_line_ids.filtered(
                lambda l: l.state in ("calculated", "client_paid") and cobra_por_margen(l)
            )
            if not lineas:
                continue
            drafted.append((move.name, len(lineas), sum(lineas.mapped("commission_amount"))))
            lineas.write({"state": "draft"})

        # --- Reparación: las que nunca debieron ir a Borrador ---
        # La primera versión de esta acción mandaba a Borrador todas las
        # comisiones de la factura, también las de licenciamiento, instalación
        # o soporte, que no dependen de la analítica. Devolverlas es cosa suya:
        # quien las movió tiene que saber traerlas de vuelta, o se quedan
        # frenadas para siempre sin que nadie sepa por qué.
        #
        # Se reconocen porque están en Borrador, no cobran por margen y ya
        # tenían un cálculo hecho. Una comisión que nunca se calculó no tiene
        # importe ni desglose, y esa sí se queda donde está.
        repaired = []
        for move in vendidas.mapped("move_id"):
            sobrantes = move.commission_line_ids.filtered(
                lambda l: l.state == "draft"
                and not cobra_por_margen(l)
                and (l.detail_ids or l.commission_amount)
            )
            if not sobrantes:
                continue
            repaired.append((move.name, len(sobrantes)))
            # Se escribe «calculada» y el propio módulo de nómina la lleva
            # desde ahí a donde corresponda según las fechas que tenga.
            sobrantes.write({"state": "calculated"})

        # --- Vuelta: las que ya tienen la analítica y esperan recálculo ---
        recomputed, failed = [], 0
        for move in resueltas:
            lineas = move.commission_line_ids.filtered(
                lambda l: l.state == "draft" and cobra_por_margen(l)
            )
            if not lineas:
                continue
            antes = sum(lineas.mapped("commission_amount"))
            try:
                with self.env.cr.savepoint():
                    move.compute_commision_invoice()
            except Exception as err:  # noqa: BLE001 - se registra y se sigue
                failed += 1
                _logger.warning(
                    "account_custom: %s tiene la analítica puesta pero no se "
                    "pudo recalcular: %s",
                    move.name,
                    err,
                )
                continue
            recomputed.append(
                (move.name, antes, sum(move.commission_line_ids.mapped("commission_amount")))
            )

        _logger.info(
            "account_custom: comisiones a borrador — %s factura(s) con hardware "
            "sin analítica dejan su comisión en Borrador; %s factura(s) ya "
            "corregidas se han recalculado; %s comisión(es) que no cobran por "
            "margen se han sacado de Borrador; %s no se pudieron recalcular. "
            "Las facturas no se han tocado.",
            len(drafted),
            len(recomputed),
            sum(n for _, n in repaired),
            failed,
        )
        for name, cuantas in repaired:
            _logger.info(
                "account_custom: %s — %s comisión(es) devueltas de Borrador: no "
                "cobran por margen, así que la analítica no les afecta.",
                name,
                cuantas,
            )
        for name, cuantas, importe in drafted:
            _logger.warning(
                "account_custom: %s — %s comisión(es) a Borrador (%.2f sin "
                "validar hasta que se ponga la cuenta analítica).",
                name,
                cuantas,
                importe,
            )
        for name, antes, despues in recomputed:
            _logger.warning(
                "account_custom: %s — recalculada tras poner la analítica: "
                "%.2f → %.2f",
                name,
                antes,
                despues,
            )

        return {
            "drafted": len(drafted),
            "recomputed": len(recomputed),
            "repaired": sum(n for _, n in repaired),
            "failed": failed,
            "detalle_borrador": drafted,
            "detalle_recalculo": recomputed,
            "detalle_reparadas": repaired,
        }

    def _cron_review_missing_analytic(self, pattern="utilidad"):
        """Lista las facturas con hardware al que le falta la cuenta analítica.

        Sin cuenta analítica no hay proyecto al que imputar los costes, así que
        no hay nada que restar y el margen acaba siendo igual a lo facturado:
        la comisión sale más alta de lo que toca y nadie lo nota, porque el
        número que aparece es perfectamente plausible.

        **No cambia nada y no pasa ninguna factura a borrador.** No hace falta:
        la cuenta analítica se puede escribir en una factura ya contabilizada,
        y Odoo genera solos sus apuntes analíticos. Devolver a borrador una
        factura contabilizada rompería su conciliación con los pagos y su
        numeración electrónica, que es un precio altísimo por un dato que se
        puede corregir sin tocar nada de eso.

        Marca aparte las que ya tienen comisiones calculadas: esas, además de
        la analítica, hay que recalcularlas.
        """
        Parameter = self.env["commission.parameter"]
        Rule = self.env["product.commission.line"]

        concepts = Parameter._margin_concepts(pattern)
        rules = Rule.search([("parameter_id", "in", concepts.ids)])
        templates = rules.product_tmpl_id
        if not templates:
            _logger.info(
                "account_custom: ningún producto comisiona por utilidad ni por "
                "margen. No hay nada que revisar."
            )
            return []

        lines = self.env["account.move.line"].search(
            [
                ("display_type", "=", "product"),
                ("product_id.product_tmpl_id", "in", templates.ids),
                ("move_id.move_type", "=", "out_invoice"),
                ("move_id.state", "=", "posted"),
                ("analytic_distribution", "=", False),
            ]
        )
        if not lines:
            _logger.info(
                "account_custom: todas las líneas de productos que comisionan "
                "por margen tienen cuenta analítica. Nada que corregir."
            )
            return []

        pendientes = []
        for move in lines.mapped("move_id").sorted("invoice_date"):
            suyas = lines.filtered(lambda l, m=move: l.move_id == m)
            pendientes.append(
                {
                    "factura": move.name,
                    "fecha": move.invoice_date,
                    "cliente": move.partner_id.name,
                    "lineas": len(suyas),
                    "importe": sum(suyas.mapped("price_subtotal")),
                    "con_comisiones": bool(move.commission_line_ids),
                }
            )

        urgentes = [p for p in pendientes if p["con_comisiones"]]
        _logger.info(
            "account_custom: analítica pendiente — %s factura(s) con %s línea(s) "
            "de productos que comisionan por margen y sin cuenta analítica. "
            "De ellas, %s ya tienen comisiones calculadas y habrá que "
            "recalcularlas después de corregir.",
            len(pendientes),
            len(lines),
            len(urgentes),
        )
        for p in pendientes:
            _logger.warning(
                "account_custom: %s (%s, %s) — %s línea(s) sin analítica por "
                "%.2f.%s",
                p["factura"],
                p["fecha"],
                p["cliente"] or "?",
                p["lineas"],
                p["importe"],
                " YA TIENE COMISIONES CALCULADAS." if p["con_comisiones"] else "",
            )
        return pendientes

    def _cron_review_utility_bracket(self, pattern="utilidad"):
        """Lista las comisiones cuyo tramo de utilidad ya no encaja con su base.

        Los conceptos van por tramos —«Hardware Utilidad 20-50M», «50-100M»— y
        el tramo lo elige a mano quien calcula la comisión, en la pestaña
        Comisiones de la factura. Mientras la base era lo facturado, se elegía
        mirando la facturación; ahora que la base es el margen, el tramo que
        corresponde puede ser otro: un proyecto que factura 86 millones con 41
        de utilidad deja de estar en «50-100M» y pasa a «20-50M».

        Esto **no cambia nada**: solo mira e informa, porque elegir el tramo es
        una decisión de negocio y depende de acuerdos que no están en el
        sistema. Conviene lanzarla **después** de «calcular los conceptos de
        Utilidad sobre el margen», que es cuando las bases ya son márgenes.

        El tramo se lee del propio nombre del concepto: «20-50M» son veinte a
        cincuenta millones, «100M+» de cien en adelante. Un concepto cuyo
        nombre no lleve tramo se ignora, no se adivina.
        """
        Parameter = self.env["commission.parameter"]
        concepts = Parameter._margin_concepts(pattern)

        tramos = {c.id: c._utility_range() for c in concepts if c._utility_range()}
        if not tramos:
            _logger.warning(
                "account_custom: ningún concepto de «%s» lleva un tramo en el "
                "nombre. No hay nada que revisar.",
                pattern,
            )
            return []

        pendientes = self.env["product.commission.line"].search_count(
            [
                ("parameter_id", "in", list(tramos)),
                ("application_method", "!=", "margin"),
            ]
        )
        if pendientes:
            _logger.warning(
                "account_custom: %s regla(s) de tramo siguen calculando sobre "
                "lo facturado. Lance antes «Comisiones: calcular los conceptos "
                "de Utilidad sobre el margen» o esta revisión comparará el "
                "tramo contra una base que no es el margen.",
                pendientes,
            )

        Detail = self.env["invoice.commission.detail"]
        detalles = Detail.search([("parameter_id", "in", list(tramos))])

        # La base que decide el tramo es la del proyecto, no la de una línea
        # suelta: se suman las del mismo concepto dentro de cada factura.
        acumulado = {}
        for det in detalles:
            clave = (det.invoice_id, det.employee_id, det.parameter_id)
            acumulado[clave] = acumulado.get(clave, 0.0) + det.base_amount

        descuadres = []
        for (move, employee, concept), base in acumulado.items():
            desde, hasta = tramos[concept.id]
            if desde <= base < hasta:
                continue
            encaja = Parameter._range_for_amount(base, concepts)
            corresponde = [encaja.name] if encaja else []
            descuadres.append(
                (
                    move.name,
                    employee.name,
                    concept.name,
                    base,
                    corresponde[0] if corresponde else "ningún tramo configurado",
                )
            )

        descuadres.sort(key=lambda d: -d[3])
        _logger.info(
            "account_custom: revisión de tramos — %s comisión(es) con tramo de "
            "utilidad revisadas, %s con el tramo descuadrado.",
            len(acumulado),
            len(descuadres),
        )
        for name, employee, concept, base, corresponde in descuadres:
            _logger.warning(
                "account_custom: %s — %s tiene «%s» con base %.2f; le "
                "correspondería «%s».",
                name,
                employee or "?",
                concept,
                base,
                corresponde,
            )
        return descuadres

    def write(self, vals):
        """Se salta la escritura del estado de comisión cuando no cambia nada.

        El cálculo del módulo original termina con
        ``self.commission_state = 'calculated'`` en cada factura, y casi
        siempre le está escribiendo el valor que ya tenía. Parece inofensivo,
        pero un ``write`` sobre ``account.move`` arrastra la cadena entera de
        módulos que extienden la factura —facturación electrónica DIAN,
        suscripciones, compras, el módulo venezolano— y el recálculo de sus
        líneas dinámicas: unos 120 ms cada vez.

        Medido en el recálculo en lote: de los 39 segundos que tardaban 277
        facturas, la mitad se iba en reescribir un dato que no cambiaba.

        La guarda es deliberadamente estrecha: solo cuando lo único que se
        escribe es el estado de comisión y ya vale eso. Cualquier otra
        escritura pasa intacta.
        """
        if list(vals) == ["commission_state"] and all(
            move.commission_state == vals["commission_state"] for move in self
        ):
            return True
        return super().write(vals)

    def _cron_apply_margin_base(self, pattern="utilidad", recompute=True):
        """Pone en «Margen del Proyecto» las reglas cuyo concepto habla de utilidad.

        Los conceptos ya se llamaban por la utilidad —«Hardware Utilidad
        50-100M»— pero las reglas los aplicaban sobre lo facturado, así que la
        comisión salía sobre los ingresos y no sobre la ganancia. Esto las
        alinea con su propio nombre.

        Se lanza **a mano** y no pasa nada por lanzarla dos veces: la segunda no
        encuentra ninguna regla que cambiar y se limita a decirlo. Tampoco es un
        candado: si mañana alguien decide que un producto vuelve a comisionar
        sobre la facturación, lo cambia en la ficha y esta acción no lo va a
        deshacer sola.

        Después recalcula **solo** las facturas que venden esos productos, y
        nunca una que tenga alguna comisión ya liquidada, porque cambiarle el
        importe falsearía la nómina en la que se pagó. Cada importe que se mueve
        queda en el log con su valor anterior. Con ``recompute=False`` cambia
        las reglas y no toca ninguna factura.
        """
        Parameter = self.env["commission.parameter"]
        Rule = self.env["product.commission.line"]

        concepts = Parameter._margin_concepts(pattern)
        if not concepts:
            _logger.warning(
                "account_custom: ningún concepto de comisión contiene «%s». "
                "No se ha cambiado nada.",
                pattern,
            )
            return {"rules": 0, "processed": 0, "changes": []}

        rules = Rule.search(
            [
                ("parameter_id", "in", concepts.ids),
                ("application_method", "!=", "margin"),
            ]
        )
        if not rules:
            _logger.info(
                "account_custom: las %s regla(s) de los conceptos «%s» ya "
                "calculan sobre el margen. No había nada que cambiar.",
                Rule.search_count([("parameter_id", "in", concepts.ids)]),
                pattern,
            )
            return {"rules": 0, "processed": 0, "changes": []}

        templates = rules.product_tmpl_id
        _logger.info(
            "account_custom: %s regla(s) de %s producto(s) pasan a calcular "
            "sobre el margen del proyecto. Conceptos: %s.",
            len(rules),
            len(templates),
            ", ".join(sorted(concepts.mapped("name"))),
        )
        rules.write({"application_method": "margin"})

        if not recompute:
            return {"rules": len(rules), "processed": 0, "changes": []}

        # Solo las facturas que venden esos productos: recalcular el resto
        # movería importes por motivos que no tienen que ver con este cambio.
        candidates = self.search(
            [
                ("state", "=", "posted"),
                ("commission_state", "=", "calculated"),
                ("invoice_line_ids.product_id.product_tmpl_id", "in", templates.ids),
            ],
            order="invoice_date asc, id asc",
        )

        skipped_paid = processed = failed = 0
        changes = []
        for move in candidates:
            lines = move.commission_line_ids
            if not lines:
                continue
            if any(line.state in ("paid", "closed") for line in lines):
                skipped_paid += 1
                continue

            before = {line.id: line.commission_amount for line in lines}
            # El cálculo del módulo original deja TODAS las líneas en
            # «calculada», así que se lleva por delante la marca de En Mora,
            # que es la única que se pone a mano. Se anota antes para
            # devolverla después: una comisión cuya factura lleva meses sin
            # cobrarse no vuelve al circuito porque alguien recalcule.
            marcadas = {
                line.id: line.state
                for line in lines
                if line.state == "overdue"
            }
            try:
                # Un savepoint por factura: si una falla, el lote continúa.
                with self.env.cr.savepoint():
                    move.compute_commision_invoice()
            except Exception as err:  # noqa: BLE001 - se registra y se sigue
                failed += 1
                _logger.warning(
                    "account_custom: no se pudo recalcular %s: %s", move.name, err
                )
                continue

            processed += 1
            for line in move.commission_line_ids:
                if line.id in marcadas and line.state != marcadas[line.id]:
                    line.with_context(sin_sincronizar_estado=True).state = (
                        marcadas[line.id]
                    )
            for line in move.commission_line_ids:
                previous = before.get(line.id)
                if previous is None:
                    continue
                if (
                    move.currency_id.compare_amounts(line.commission_amount, previous)
                    != 0
                ):
                    changes.append(
                        (
                            move.name,
                            line.employee_id.name,
                            previous,
                            line.commission_amount,
                        )
                    )

        _logger.info(
            "account_custom: base por margen — %s regla(s) cambiadas, "
            "%s factura(s) recalculadas, %s omitidas por tener comisiones "
            "liquidadas, %s con error, %s importes modificados.",
            len(rules),
            processed,
            skipped_paid,
            failed,
            len(changes),
        )
        for name, employee, previous, current in changes:
            _logger.warning(
                "account_custom: %s — %s: %s → %s",
                name,
                employee or "?",
                previous,
                current,
            )

        return {
            "rules": len(rules),
            "processed": processed,
            "skipped_paid": skipped_paid,
            "failed": failed,
            "changes": changes,
        }

    def _commission_lines_frozen(self, lines):
        """¿Hay algo en esta factura cuyo importe ya no se puede mover?

        Liquidada y Cerrada son las exclusiones que conoce este módulo: ese
        dinero ya salió. Se recalcula la factura **entera** o no se recalcula,
        porque el cálculo del módulo original reescribe todas sus líneas de una
        vez; por eso basta con que una esté congelada para saltarla toda.

        Es un método aparte para que ``custom_payroll`` pueda añadir su propio
        motivo de congelación —una comisión dentro de un recibo ya confirmado—
        sin que contabilidad tenga que saber nada de nóminas.
        """
        return any(line.state in ("paid", "closed") for line in lines)

    def _cron_recompute_commissions(
        self, limit=None, only_missing_detail=False, guardar_analitica=True
    ):
        """El proceso maestro: recalcula todo y deja cada comisión en su sitio.

        Es la operación de cabecera, la que se usa cuando algo cambió en la
        facturación —se corrige una factura, se anula, llega documentación nueva
        de un proveedor y cambia la analítica del proyecto— y hay que poner las
        comisiones al día sin ir mirando una por una qué hace falta.

        Hace dos cosas seguidas, y en este orden por un motivo concreto:

        1. **Recalcula** las comisiones de todas las facturas contabilizadas.
        2. **Aplica la guarda de la analítica**: manda a Borrador lo que cobra
           sobre el margen y todavía no tiene proyecto, y saca de Borrador lo
           que sí se puede calcular.

        El orden importa porque el cálculo del módulo original escribe
        ``state = 'calculated'`` en todas las líneas de la factura. Si la guarda
        fuese antes, el recálculo se la comería y las comisiones sin analítica
        volverían a parecer buenas.

        **Alcance**: todos los estados menos Liquidada y Cerrada. Una factura
        con alguna comisión ya liquidada se salta entera —cambiarle el importe
        falsearía la nómina en la que se pagó— y se informa de cuántas fueron.

        Ojo: recalcular aplica las tarifas *actuales* del producto, así que un
        importe antiguo puede moverse. Por eso queda en el log cada cambio, con
        el importe anterior y el nuevo.

        Los dos parámetros son para casos sueltos:
        ``only_missing_detail=True`` acota a las que no tienen desglose, y
        ``guardar_analitica=False`` recalcula sin tocar estados.
        """
        candidates = self.search(
            [("state", "=", "posted"), ("commission_line_ids", "!=", False)],
            order="invoice_date asc, id asc",
        )

        skipped_paid = processed = failed = 0
        changes = []
        for move in candidates:
            lines = move.commission_line_ids
            if not lines:
                continue
            if self._commission_lines_frozen(lines):
                skipped_paid += 1
                continue
            if only_missing_detail and lines.detail_ids:
                continue

            before = {line.id: line.commission_amount for line in lines}
            # El cálculo del módulo original deja TODAS las líneas en
            # «calculada», así que se lleva por delante la marca de En Mora,
            # que es la única que se pone a mano. Se anota antes para
            # devolverla después: una comisión cuya factura lleva meses sin
            # cobrarse no vuelve al circuito solo porque alguien recalcule.
            marcadas = {
                line.id: line.state
                for line in lines
                if line.state == "overdue"
            }
            try:
                # Un savepoint por factura: si una falla, el lote continúa.
                with self.env.cr.savepoint():
                    move.compute_commision_invoice()
            except Exception as err:  # noqa: BLE001 - se registra y se sigue
                failed += 1
                _logger.warning(
                    "account_custom: no se pudo recalcular %s: %s", move.name, err
                )
                continue

            processed += 1
            for line in move.commission_line_ids:
                if line.id in marcadas and line.state != marcadas[line.id]:
                    line.with_context(sin_sincronizar_estado=True).state = (
                        marcadas[line.id]
                    )
            for line in move.commission_line_ids:
                previous = before.get(line.id)
                if previous is None:
                    continue
                if (
                    move.currency_id.compare_amounts(line.commission_amount, previous)
                    != 0
                ):
                    changes.append(
                        (
                            move.name,
                            line.employee_id.name,
                            previous,
                            line.commission_amount,
                        )
                    )

            if limit and processed >= limit:
                break

        # La guarda va DESPUÉS del recálculo: el cálculo del módulo original
        # deja todas las líneas en «calculada», así que es aquí donde se decide
        # qué se queda frenado por falta de analítica y qué se suelta.
        guarda = {}
        if guardar_analitica:
            guarda = self._cron_draft_commissions_missing_analytic()

        _logger.info(
            "account_custom: recálculo en lote — %s facturas recalculadas, "
            "%s omitidas por tener comisiones liquidadas o cerradas, %s con "
            "error, %s importes modificados. Guarda de analítica: %s factura(s) "
            "a Borrador, %s comisión(es) devueltas.",
            processed,
            skipped_paid,
            failed,
            len(changes),
            guarda.get("drafted", 0),
            guarda.get("repaired", 0),
        )
        for name, employee, previous, current in changes:
            _logger.warning(
                "account_custom: %s — %s: %s → %s",
                name,
                employee or "?",
                previous,
                current,
            )

        return {
            "processed": processed,
            "skipped_paid": skipped_paid,
            "failed": failed,
            "changes": changes,
            "guarda": guarda,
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

    def _calculate_base_amount(self, inv_line, rule):
        """Añade el margen del proyecto a las dos bases del módulo original."""
        if rule.application_method == "margin":
            return self._get_project_margin(inv_line)
        return super()._calculate_base_amount(inv_line, rule)

    def _get_project_margin(self, inv_line):
        """Lo cobrado en esta línea menos la inversión imputada al proyecto.

        La inversión son los costes que las facturas de proveedor dejaron en
        la cuenta analítica de la línea. Si no hubo ninguno —porque el
        proyecto no generó gastos de inversión, o porque la línea ni siquiera
        lleva cuenta analítica—, no hay nada que restar y la comisión sale
        sobre lo cobrado, igual que con el método "Base".
        """
        return inv_line.price_subtotal - self._get_project_investment(inv_line)

    def _get_project_investment(self, inv_line):
        """Parte de la inversión del proyecto que le toca a esta línea.

        Solo se miran los apuntes analíticos negativos, que son los gastos.
        Los ingresos no se tocan: lo cobrado ya sale del subtotal de la propia
        línea, y contarlo dos veces falsearía el margen.

        Cuando varias líneas facturadas apuntan al mismo proyecto, la
        inversión se **reparte** entre ellas en proporción a lo que factura
        cada una. Si no se repartiera, cada línea se restaría el gasto entero
        y el margen saldría negativo tantas veces como líneas hubiera. Así, la
        suma de las bases de todas las líneas del proyecto es exactamente el
        margen del proyecto.

        El reparto usa el subtotal de cada línea sin ponderar por su
        porcentaje de distribución, algo que solo difiere si una línea se
        reparte entre varios proyectos a la vez.
        """
        distribution = inv_line.analytic_distribution or {}
        if not distribution:
            return 0.0

        AnalyticLine = self.env["account.analytic.line"].sudo()
        MoveLine = self.env["account.move.line"].sudo()
        investment = 0.0
        for key, percentage in distribution.items():
            # Una clave puede referirse a varias cuentas a la vez ("5,7").
            account_ids = [int(part) for part in str(key).split(",") if part]
            if not account_ids:
                continue

            costs = AnalyticLine.search(
                [
                    ("account_id", "in", account_ids),
                    ("amount", "<", 0),
                ]
            )
            total_cost = -sum(costs.mapped("amount"))
            if not total_cost:
                continue

            peers = MoveLine.search(
                [
                    ("distribution_analytic_account_ids", "in", account_ids),
                    ("move_id.move_type", "=", "out_invoice"),
                    ("move_id.state", "=", "posted"),
                    ("display_type", "=", "product"),
                ]
            )
            billed = sum(peers.mapped("price_subtotal"))
            share = (inv_line.price_subtotal / billed) if billed else 1.0
            investment += total_cost * share * (percentage or 0.0) / 100.0
        return investment

    def _apply_minimum_commission(self, commission_amount, rule, inv_line):
        """Sube la comisión hasta el mínimo, si no lo alcanza.

        En instalación y soporte hay trabajos pequeños cuya comisión sale
        ridícula, así que hay un suelo. Tres cosas que conviene no perder de
        vista:

        * **El suelo se mide sobre el total a repartir.** Si cinco comerciales
          se reparten 12.000 y el mínimo son 50.000, la factura paga 50.000 y
          a cada uno le llegan 10.000. Hasta el 29-09-2026 esto funcionaba al
          revés —el mínimo era por comercial y la factura acababa pagando
          250.000—, y en esa reunión Xilean lo dejó explícito: «el piso mínimo
          aplica sobre el monto total de la comisión a repartir, no por
          persona ni sobre la base imponible». Quien necesite el
          comportamiento anterior lo tiene en el concepto, en «El mínimo
          aplica».
        * **El mínimo puede venir de dos sitios.** De la regla del producto,
          como siempre, y del concepto, que es donde se configura una vez para
          todas sus reglas. Manda el más alto de los dos.
        * **Un cero también sube.** Si la regla aplica pero el cálculo da cero
          —base cero, porcentaje cero—, se paga el mínimo igual.

        Ojo con lo que **no** sube: una comisión que se queda en cero porque el
        empleado eligió un parámetro sin tarifa para su departamento nunca pasa
        por aquí, porque en ese caso ninguna regla llega a aplicarse. Esas
        siguen en cero con su aviso, que es lo correcto: no hay trabajo
        comisionable, hay un error de configuración.
        """
        moneda_factura = inv_line.currency_id or self.currency_id
        compania = self.company_id or self.env.company
        fecha = self.invoice_date or fields.Date.context_today(self)

        # El mínimo está en la moneda de la regla y la comisión en la de la
        # factura. Sin convertir, un mínimo de 50.000 pesos aplicado a una
        # factura en dólares sería una barbaridad.
        minimo = self._minimum_in_invoice_currency(
            rule.minimum_amount, rule.currency_id, moneda_factura, compania, fecha,
            "la regla «%s»" % (rule.parameter_id.name or "?"),
        )
        minimo = max(
            minimo,
            self._minimum_in_invoice_currency(
                rule.parameter_id.minimum_amount,
                rule.parameter_id.minimum_currency_id,
                moneda_factura, compania, fecha,
                "el concepto «%s»" % (rule.parameter_id.name or "?"),
            ),
        )
        if not minimo:
            return commission_amount

        elegibles = self.commission_line_ids.filtered(
            lambda emp: (
                emp.employee_id.department_id == rule.department_id
                and rule.parameter_id in emp.params_ids
                and (
                    not emp.commisionable_line_ids
                    or inv_line in emp.commisionable_line_ids
                )
            )
        )
        if not elegibles:
            return commission_amount

        divisor = len(elegibles) if rule.employee_divisible else 1
        por_comercial = commission_amount / divisor

        if rule.parameter_id.minimum_scope == "employee":
            if por_comercial >= minimo:
                return commission_amount
            subido = minimo * divisor
            reparto = "%.2f por comercial × %s" % (minimo, divisor)
        else:
            if commission_amount >= minimo:
                return commission_amount
            subido = minimo
            reparto = (
                "%.2f al total, que se reparte entre %s" % (minimo, divisor)
                if divisor > 1
                else "%.2f al total" % minimo
            )

        _logger.info(
            "account_custom: %s — «%s» sube de %.2f a %.2f por el mínimo de %s.",
            self.name,
            rule.parameter_id.name or "?",
            commission_amount,
            subido,
            reparto,
        )
        return subido

    def _minimum_in_invoice_currency(
        self, minimo, moneda_minimo, moneda_factura, compania, fecha, origen
    ):
        """Pasa un mínimo a la moneda de la factura, avisando si no se pudo.

        Odoo devuelve el mismo importe cuando no encuentra tasa, así que un
        mínimo pensado en pesos se aplicaría tal cual sobre una factura en
        dólares sin que nada lo delate. Aquí se detecta y se registra.
        """
        if not minimo:
            return 0.0
        if not moneda_minimo or not moneda_factura or moneda_minimo == moneda_factura:
            return minimo
        convertido = moneda_minimo._convert(minimo, moneda_factura, compania, fecha)
        if convertido == minimo:
            _logger.warning(
                "account_custom: %s — el mínimo de %s está en %s y la factura "
                "en %s, pero la conversión no cambió el importe: probablemente "
                "falte la tasa de cambio. Se aplican %.2f %s tal cual.",
                self.name, origen, moneda_minimo.name, moneda_factura.name,
                minimo, moneda_factura.name,
            )
        return convertido

    def _distribute_commission(
        self, commission_amount, rule, line_commissions, inv_line
    ):
        """Reparte la comisión (lógica original) y anota el desglose.

        El reparto en sí lo sigue haciendo el módulo original: aquí solo se
        replica el filtro de elegibilidad para saber a qué empleados les tocó y
        con qué base, que es lo único que el cálculo original no conserva.
        """
        # El mínimo se aplica ANTES de llamar al reparto, pero calculado sobre
        # lo que va a cobrar cada comercial, no sobre el total del concepto.
        commission_amount = self._apply_minimum_commission(
            commission_amount, rule, inv_line
        )

        res = super()._distribute_commission(
            commission_amount, rule, line_commissions, inv_line
        )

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
                and (
                    not emp.commisionable_line_ids
                    or inv_line in emp.commisionable_line_ids
                )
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
            sink.append(
                {
                    "commission_line_id": emp_line.id,
                    "move_line_id": inv_line.id,
                    "parameter_id": rule.parameter_id.id,
                    "application_method": rule.application_method,
                    "calculation_method": rule.calculation_method,
                    "base_amount": base_share,
                    "percentage": (
                        rule.percentage
                        if rule.calculation_method == "percentage"
                        else 0.0
                    ),
                    "fixed_amount": (
                        rule.fixed_amount if rule.calculation_method == "fixed" else 0.0
                    ),
                    "amount": amount_share,
                    "employee_divisible": rule.employee_divisible,
                }
            )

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
            self.env["invoice.commission.detail"].create(sink)

        return res
