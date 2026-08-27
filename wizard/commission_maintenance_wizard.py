import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class CommissionMaintenanceWizard(models.TransientModel):
    """Las operaciones de mantenimiento de comisiones, en un sitio y en orden.

    Estas operaciones ya existían como acciones planificadas desactivadas, y ahí
    siguen. El problema no era lanzarlas: era que el resultado solo quedaba en el
    log del servidor, al que las analistas no tienen acceso. Aquí eligen la
    operación, leen antes lo que hace y ven después lo que pasó en la misma
    pantalla.

    La lista de operaciones se arma en ``_maintenance_tasks``, y cada una se
    ejecuta en su método ``_run_<clave>``. Un módulo que dependa de este puede
    añadir las suyas extendiendo ese método, sin tocar nada de aquí.
    """

    _name = "commission.maintenance.wizard"
    _description = "Mantenimiento de Comisiones"

    task = fields.Selection(
        selection="_selection_task",
        string="Operación",
        required=True,
        help="Qué se va a hacer. Debajo se explica antes de ejecutarlo.",
    )

    explanation = fields.Text(
        string="Qué hace",
        compute="_compute_explanation",
    )

    result = fields.Text(string="Resultado", readonly=True)

    executed = fields.Boolean(readonly=True)

    # ------------------------------------------------------------------
    # Catálogo de operaciones
    # ------------------------------------------------------------------

    @api.model
    def _maintenance_tasks(self):
        """Operaciones disponibles, en el orden en que suelen hacer falta."""
        return [
            {
                "key": "recompute",
                "name": "Recalcular las comisiones en lote",
                "help": "La operación de cabecera: la que se usa cuando algo "
                "cambió en la facturación —se corrigió una factura, se anuló, "
                "llegó documentación nueva de un proveedor y cambió la "
                "analítica del proyecto—.\n\nRecalcula todas las comisiones y "
                "después deja cada una en su sitio: manda a Borrador lo que "
                "cobra sobre el margen y aún no tiene proyecto, y saca de "
                "Borrador lo que ya se puede calcular. Todo en una sola "
                "pasada.\n\nToca todos los estados menos Liquidada y Cerrada: "
                "esas se saltan enteras, porque ese dinero ya salió.\n\nOjo: "
                "aplica las tarifas de hoy, así que un importe antiguo puede "
                "moverse. Cada cambio queda registrado con su valor anterior.",
            },
            {
                "key": "analytic_review",
                "name": "Listar el hardware sin cuenta analítica",
                "help": "Solo mira e informa. Busca las facturas contabilizadas "
                "que venden productos que comisionan sobre el margen y no "
                "llevan la cuenta analítica del proyecto. Sin ella no hay "
                "costes que restar y la comisión sale más alta de lo que toca. "
                "No cambia nada.",
            },
            {
                "key": "analytic_draft",
                "name": "Pasar esas comisiones a Borrador",
                "help": "Devuelve a Borrador las comisiones de esas facturas, "
                "para que no se liquiden con un importe que todavía no es "
                "bueno. Las facturas no se tocan: siguen contabilizadas y "
                "conciliadas.\n\nLanzarla otra vez después de poner la cuenta "
                "analítica recalcula las que ya estén corregidas y las devuelve "
                "a su estado normal.\n\nSolo frena los conceptos que se cobran "
                "sobre el margen. Si encuentra en Borrador comisiones de "
                "licenciamiento, instalación o soporte, que no dependen del "
                "proyecto, las saca de ahí. Nunca toca una liquidada o cerrada.",
            },
            {
                "key": "margin_base",
                "name": "Calcular los conceptos de Utilidad sobre el margen",
                "help": "Los conceptos que se llaman por la utilidad pasan a "
                "calcularse sobre el margen del proyecto —lo facturado menos lo "
                "que costó— en lugar de sobre la venta entera. Después "
                "recalcula solo las facturas que venden esos productos.\n\n"
                "Lanzarla dos veces no hace daño: la segunda no encuentra nada "
                "que cambiar.",
            },
            {
                "key": "bracket_review",
                "name": "Revisar el tramo de utilidad elegido",
                "help": "Solo mira e informa. Al pasar la base a margen, el "
                "tramo elegido en la factura puede dejar de encajar: un "
                "proyecto que factura 86 millones con 41 de utilidad ya no está "
                "en «50-100M». Deja la lista de las que hay que repasar a mano.",
            },
            {
                "key": "periods",
                "name": "Renumerar el periodo de los clientes",
                "help": "Vuelve a numerar la secuencia de facturas de cada "
                "cliente. Hace falta cuando se anula o se rectifica una factura "
                "antigua y la cuenta se descoloca.",
            },
            {
                "key": "monedas",
                "name": "Poner al día las monedas y sus tasas",
                "help": "La puesta en marcha del cálculo en varias monedas. "
                "Hace tres cosas seguidas, en el único orden en que "
                "funcionan:\n\n"
                "1. Migra el bolívar de VEF a VES, si todavía está como VEF. "
                "No cambia ningún importe: los asientos siguen valiendo lo "
                "mismo, cambia la etiqueta de la moneda.\n"
                "2. Trae el histórico de tasas de cambio de todas las monedas "
                "en uso, desde enero de 2024.\n"
                "3. Rehace la conversión de las comisiones no liquidadas, que "
                "hasta entonces no tenían tasa con la que convertirse.\n\n"
                "Repetible: la migración no hace nada si ya está hecha, el "
                "histórico no reescribe lo que ya está y el recálculo llega "
                "siempre al mismo resultado.\n\n"
                "Necesita salida a internet: consulta el Banco Central "
                "Europeo, el Banco de la República y la tasa oficial del BCV.",
            },
            {
                "key": "collection",
                "name": "Actualizar las fechas de cobro",
                "help": "Repasa los pagos registrados y pone al día la fecha en "
                "que el cliente pagó cada factura, que es la que decide cuándo "
                "una comisión se puede llevar a nómina.",
            },
        ]

    @api.model
    def _selection_task(self):
        return [(t["key"], t["name"]) for t in self._maintenance_tasks()]

    @api.depends("task")
    def _compute_explanation(self):
        ayudas = {t["key"]: t["help"] for t in self._maintenance_tasks()}
        for wizard in self:
            wizard.explanation = ayudas.get(wizard.task, "")

    # ------------------------------------------------------------------
    # Ejecución
    # ------------------------------------------------------------------

    def action_run(self):
        self.ensure_one()
        _logger.info(
            "account_custom: mantenimiento «%s» lanzado por %s.",
            self.task,
            self.env.user.login,
        )
        self.write(
            {
                "result": getattr(self, "_run_%s" % self.task)(),
                "executed": True,
            }
        )
        # Se devuelve el mismo asistente para que el resultado se lea en
        # pantalla, en vez de quedar solo en el log del servidor.
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_back(self):
        """Volver a elegir: se abre un asistente limpio.

        Vaciar el de antes no valía: «Operación» es obligatorio, así que
        ponerlo a falso reventaba con un error de validación en cuanto se
        pulsaba el botón. Abrir uno nuevo es además lo que se espera, porque
        deja el formulario como recién entrado.
        """
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "view_mode": "form",
            "target": "new",
        }

    # ------------------------------------------------------------------
    # Una por operación
    # ------------------------------------------------------------------

    def _run_analytic_review(self):
        pendientes = self.env["account.move"]._cron_review_missing_analytic()
        if not pendientes:
            return (
                "Todo en orden: no hay ninguna factura de hardware sin cuenta "
                "analítica."
            )
        urgentes = [p for p in pendientes if p["con_comisiones"]]
        lineas = [
            "%s factura(s) venden productos que comisionan sobre el margen y no "
            "llevan cuenta analítica." % len(pendientes),
            "De ellas, %s ya tienen comisiones calculadas: esas son las "
            "urgentes." % len(urgentes),
            "",
            "Las de mayor importe:",
        ]
        for p in sorted(pendientes, key=lambda x: -x["importe"])[:15]:
            lineas.append(
                "   %-16s %-28s %14s %s"
                % (
                    p["factura"] or "?",
                    (p["cliente"] or "?")[:28],
                    "{:,.2f}".format(p["importe"]),
                    "← ya tiene comisiones" if p["con_comisiones"] else "",
                )
            )
        if len(pendientes) > 15:
            lineas.append("   ... y %s más." % (len(pendientes) - 15))
        lineas += [
            "",
            "Se corrigen sin pasar las facturas a borrador: en Contabilidad → "
            "Apuntes contables se pueden seleccionar varias líneas y asignarles "
            "el proyecto de una vez.",
        ]
        return "\n".join(lineas)

    def _run_analytic_draft(self):
        res = self.env["account.move"]._cron_draft_commissions_missing_analytic()
        lineas = [
            "%s factura(s) dejan su comisión en Borrador por falta de cuenta "
            "analítica." % res["drafted"],
            "%s factura(s) que ya la tienen puesta se han recalculado."
            % res["recomputed"],
        ]
        if res.get("repaired"):
            lineas.append(
                "%s comisión(es) se han sacado de Borrador: son de conceptos "
                "que no dependen del proyecto —licenciamiento, instalación, "
                "soporte— y nunca debieron frenarse." % res["repaired"]
            )
        if res.get("failed"):
            lineas.append(
                "%s no se pudieron recalcular; suele ser que les falta "
                "seleccionar los conceptos de comisión." % res["failed"]
            )
        if res.get("detalle_borrador"):
            lineas += ["", "Pasan a Borrador:"]
            for name, cuantas, importe in res["detalle_borrador"][:15]:
                lineas.append(
                    "   %-16s %s comisión(es)  %14s sin validar"
                    % (name, cuantas, "{:,.2f}".format(importe))
                )
        if res.get("detalle_recalculo"):
            lineas += ["", "Recalculadas tras poner la analítica:"]
            for name, antes, despues in res["detalle_recalculo"][:15]:
                lineas.append(
                    "   %-16s %14s → %14s"
                    % (name, "{:,.2f}".format(antes), "{:,.2f}".format(despues))
                )
        lineas += ["", "Ninguna factura ha cambiado de estado."]
        return "\n".join(lineas)

    def _run_margin_base(self):
        res = self.env["account.move"]._cron_apply_margin_base()
        if not res["rules"]:
            return (
                "No había nada que cambiar: los conceptos de utilidad ya "
                "calculan sobre el margen del proyecto."
            )
        lineas = [
            "%s regla(s) de producto pasan a calcular sobre el margen."
            % res["rules"],
            "%s factura(s) recalculadas, %s omitidas por tener comisiones ya "
            "liquidadas." % (res["processed"], res.get("skipped_paid", 0)),
        ]
        if res.get("changes"):
            lineas += ["", "Importes que cambian:"]
            for name, employee, antes, despues in res["changes"][:20]:
                lineas.append(
                    "   %-16s %-26s %14s → %14s"
                    % (
                        name or "?",
                        (employee or "?")[:26],
                        "{:,.2f}".format(antes),
                        "{:,.2f}".format(despues),
                    )
                )
        else:
            lineas.append("Ningún importe se ha movido.")
        lineas += [
            "",
            "Conviene lanzar ahora «Revisar el tramo de utilidad elegido».",
        ]
        return "\n".join(lineas)

    def _run_bracket_review(self):
        descuadres = self.env["account.move"]._cron_review_utility_bracket()
        if not descuadres:
            return (
                "Todos los tramos elegidos encajan con la utilidad de su "
                "proyecto. No hay nada que corregir."
            )
        lineas = [
            "%s comisión(es) tienen elegido un tramo que ya no corresponde a su "
            "utilidad." % len(descuadres),
            "",
            "El tramo se cambia a mano en la pestaña Comisiones de la factura, "
            "y después hay que pulsar Compute:",
            "",
        ]
        for name, employee, concept, base, corresponde in descuadres[:20]:
            lineas.append(
                "   %-16s %-24s tiene «%s» con %s → le corresponde «%s»"
                % (
                    name or "?",
                    (employee or "?")[:24],
                    concept,
                    "{:,.2f}".format(base),
                    corresponde,
                )
            )
        return "\n".join(lineas)

    def _run_recompute(self):
        res = self.env["account.move"]._cron_recompute_commissions()
        guarda = res.get("guarda") or {}
        lineas = [
            "%s factura(s) recalculadas." % res["processed"],
            "%s omitidas por tener comisiones liquidadas o cerradas."
            % res["skipped_paid"],
            "%s con error." % res["failed"],
            "%s importe(s) han cambiado." % len(res["changes"]),
        ]
        if guarda:
            lineas += [
                "",
                "Después del cálculo, la guarda de la analítica:",
                "   %s factura(s) dejan su comisión de hardware en Borrador por "
                "falta de cuenta analítica." % guarda.get("drafted", 0),
                "   %s comisión(es) salieron de Borrador porque su concepto no "
                "depende del proyecto." % guarda.get("repaired", 0),
            ]
        if res["changes"]:
            lineas += ["", "Los cambios:"]
            for name, employee, antes, despues in res["changes"][:20]:
                lineas.append(
                    "   %-16s %-26s %14s → %14s"
                    % (
                        name or "?",
                        (employee or "?")[:26],
                        "{:,.2f}".format(antes),
                        "{:,.2f}".format(despues),
                    )
                )
        return "\n".join(lineas)

    def _run_monedas(self):
        res = self.env["res.currency.rate"]._cron_puesta_al_dia_monedas()
        bolivar = res.get("bolivar") or {}
        lineas = []
        if bolivar.get("estado") == "migrado":
            lineas.append(
                "Bolívar migrado a VES. Los %s asiento(s) contables conservan "
                "sus importes: solo cambia la etiqueta de la moneda."
                % bolivar.get("asientos", 0)
            )
        else:
            lineas.append("El bolívar ya estaba en VES, no había nada que migrar.")
        lineas += [
            "%s tasa(s) de cambio nuevas." % res.get("tasas", 0),
            "%s comisión(es) reconvertidas a la moneda de su comercial."
            % res.get("comisiones", 0),
        ]

        if res.get("archivadas"):
            lineas += [
                "",
                "Ojo: %s está(n) archivada(s) y hay facturas en esa moneda. Se "
                "le(s) han cargado las tasas igual, pero para poder facturar "
                "hay que activarla(s) en Contabilidad → Configuración → "
                "Divisas." % ", ".join(res["archivadas"]),
            ]

        Comision = self.env["invoice.commission.line"]
        pendientes = Comision.search_count([("conversion_warning", "!=", False)])
        lineas += [
            "",
            (
                "Ninguna comisión queda con la conversión en duda."
                if not pendientes
                else "Quedan %s comisión(es) marcadas «Conversión a revisar». "
                "Están en el Reporte de Comisiones, con ese filtro." % pendientes
            ),
        ]
        return "\n".join(lineas)

    def _run_periods(self):
        res = self.env["account.move"]._cron_recompute_commission_periods() or {}
        if not res.get("tarifas_marcadas"):
            return (
                "No se ha numerado nada, y el motivo es de configuración: "
                "ninguna tarifa está marcada como «Cuenta para el periodo».\n\n"
                "La secuencia es el número de orden de una factura entre las "
                "del mismo cliente que llevan licenciamiento, así que sin saber "
                "qué tarifas cuentan no hay nada que numerar y todas se quedan "
                "en cero.\n\n"
                "Se arregla en Comisiones → Parámetros: marque la casilla "
                "«Cuenta para el periodo» en las tarifas de licenciamiento y "
                "vuelva a lanzar esta operación."
            )
        return (
            "Renumerados %s periodo(s) sobre %s tarifa(s) marcadas como "
            "«Cuenta para el periodo».\n"
            "%s factura(s) tienen ya un número de secuencia.\n\n"
            "Se ven en las columnas Periodo y Secuencia del Reporte de "
            "Comisiones."
            % (res.get("facturas", 0), res["tarifas_marcadas"], res.get("numeradas", 0))
        )

    def _run_collection(self):
        self.env["account.move"]._cron_sync_commission_collection()
        return (
            "Fechas de cobro puestas al día a partir de los pagos registrados. "
            "Las comisiones cuyo cliente ya pagó quedan listas para llevar a "
            "nómina."
        )
