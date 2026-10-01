import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# Conceptos de comisión. Se definen aquí porque los referencian tanto
# commission.parameter como invoice.commission.detail.
#
# En el módulo original el concepto y la tarifa conviven en el nombre libre
# ("Hardware Utilidad 0-20M 6%", "Licenciamiento Software- Año 1 10%"), lo que
# impide agrupar o filtrar por tipo de comisión. Este campo lo normaliza sin
# tocar los nombres existentes.
COMMISSION_CONCEPTS = [
    ("hardware", "Hardware"),
    ("renting", "Renting"),
    ("software", "Software"),
    ("licenciamiento", "Licenciamiento"),
    ("soporte", "Soporte técnico"),
    ("implementacion", "Implementación"),
    ("instalacion", "Instalación de equipos"),
    ("desarrollo", "Horas de desarrollo"),
    ("licitaciones", "Licitaciones"),
    ("otro", "Otro"),
]


class CommissionParameter(models.Model):
    _inherit = "commission.parameter"
    _order = "sequence, concept, name"

    concept = fields.Selection(
        selection=COMMISSION_CONCEPTS,
        string="Concepto",
        index=True,
        help="Tipo de comisión al que corresponde este parámetro. Permite "
        "agrupar y filtrar por concepto sin depender del nombre libre.",
    )
    counts_for_period = fields.Boolean(
        string="Cuenta para el periodo",
        help="Marque las tarifas de licenciamiento. El periodo de una factura "
        "es su número de orden entre las facturas del cliente que llevan "
        "algún producto con una tarifa marcada aquí. Las de hardware, "
        "instalación o soporte no deben contar.",
    )

    @api.model
    def _orphan_line_domain(self):
        """Qué es una línea del histórico huérfano, en un solo sitio.

        Lo usan el desplegable —para ofrecer solo cuentas que sirven— y el
        aviso —para no protestar por una que sí sirve—. Si cada uno llevara su
        propio criterio acabarían discrepando, y una pantalla que ofrece una
        opción y luego avisa de que está mal es peor que no avisar.
        """
        return [
            ("product_id", "=", False),
            ("display_type", "=", "product"),
            ("parent_state", "=", "posted"),
            ("move_id.move_type", "=", "out_invoice"),
        ]

    period_account_candidate_ids = fields.Many2many(
        comodel_name="account.account",
        string="Cuentas con histórico huérfano",
        compute="_compute_period_account_candidate_ids",
        help="Técnico: acota el desplegable de arriba a lo que sirve.",
    )

    def _compute_period_account_candidate_ids(self):
        """Cuentas que tienen facturas de cliente sin producto en sus líneas.

        Existe para que elegir la cuenta no sea un ejercicio de adivinanza. El
        código de cuenta se repite entre compañías y la búsqueda por código
        solo mira el de la compañía actual, así que la cuenta correcta puede
        no aparecer aunque esté ahí. Ofreciendo directamente las que tienen
        líneas huérfanas, el desplegable enseña exactamente lo que sirve —y si
        sale vacío, eso también es una respuesta: no hay histórico que rescatar
        en esta base.
        """
        filas = (
            self.env["account.move.line"]
            .sudo()
            ._read_group(
                self._orphan_line_domain(),
                groupby=["account_id"],
                aggregates=["__count"],
            )
        )
        cuentas = self.env["account.account"].browse(
            [cuenta.id for cuenta, total in filas if cuenta and total]
        )
        for registro in self:
            registro.period_account_candidate_ids = cuentas

    @api.onchange("period_account_ids")
    def _onchange_period_account_ids(self):
        """Avisa si la cuenta elegida no rescata ninguna factura.

        Hace falta porque el código de cuenta no es único entre compañías: en
        esta base hay dos cuentas 41355401, «Venta de licencias» con 3.310
        líneas del histórico y «Ingreso Por Venta de Licencias» con ninguna.
        Elegir la segunda no rompe nada —y ese es el problema: la
        renumeración se ejecuta, no falla, y no cambia un solo número—.

        Es un aviso y no un impedimento: puede haber un motivo para declarar
        una cuenta que hoy está vacía, por ejemplo antes de una migración que
        todavía no se ha hecho.
        """
        Linea = self.env["account.move.line"].sudo()
        vacias = [
            cuenta.display_name
            for cuenta in self.period_account_ids
            if not Linea.search_count(
                self._orphan_line_domain() + [("account_id", "=", cuenta.id)]
            )
        ]
        if vacias:
            return {
                "warning": {
                    "title": _("Esa cuenta no rescata ninguna factura"),
                    "message": _(
                        "No hay ninguna línea sin producto en:\n\n%s\n\n"
                        "Si hay varias cuentas con el mismo código, son de "
                        "compañías distintas y solo una lleva el histórico. "
                        "Compruebe el nombre, no solo el código.\n\n"
                        "Puede guardar igualmente: la renumeración se "
                        "ejecutará sin error, pero no cambiará ningún número.",
                        "\n".join("• %s" % v for v in vacias),
                    ),
                }
            }

    period_account_ids = fields.Many2many(
        comodel_name="account.account",
        relation="commission_parameter_period_account_rel",
        column1="parameter_id",
        column2="account_id",
        string="Cuentas del histórico migrado",
        help="Solo para facturas que vienen de una migración y se quedaron sin "
        "producto en sus líneas.\n\n"
        "Una factura de 2020 traída de otra versión de Odoo no sabe qué "
        "producto vendió, así que no puede reconocerse por su tarifa y queda "
        "fuera del conteo: el cliente parece nuevo y se le aplica el primer "
        "año cuando lleva cinco.\n\n"
        "Indicando aquí la cuenta de ingreso que usaban esas facturas, vuelven "
        "a contar. La cuenta sobrevive a las migraciones mucho mejor que la "
        "referencia del producto, que suele cambiar.\n\n"
        "Solo afecta a líneas sin producto: una factura nueva siempre lo "
        "lleva, así que nunca entra por aquí.",
    )

    # La condición de año no está en el módulo original: allí "Año 1" y
    # "Año 2+" solo se distinguen por el nombre y los elige una persona a mano.
    # Estos dos campos permiten declararlo como dato, para poder avisar y
    # sugerir. Ambos a 0 significa "sin condición", que es como se comporta
    # todo mientras nadie los rellene.
    year_from = fields.Integer(
        string="Desde el año",
        help="Primer año de relación con el cliente en el que aplica este "
        "parámetro. 0 = sin límite inferior.",
    )
    year_to = fields.Integer(
        string="Hasta el año",
        help="Último año de relación en el que aplica. 0 = sin límite "
        "superior, es decir 'de ese año en adelante'.",
    )

    sequence = fields.Integer(string="Secuencia", default=10)
    active = fields.Boolean(
        string="Activo",
        default=True,
        help="Desmarque para retirar un parámetro del uso sin borrarlo. Los "
        "parámetros archivados siguen visibles en las comisiones "
        "históricas que los referencian.",
    )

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

    # La periodicidad no es una lista cerrada: lo que manda es cada cuántos
    # meses se agrupa el pago. Trimestral son tres, semestral seis, y si mañana
    # hace falta cada cinco se pone «Otra» y ya. Las opciones con nombre están
    # para que la analista no tenga que pensar en números.
    payment_frequency = fields.Selection(
        selection=[
            ("immediate", "En cuanto se cobre"),
            ("bimonthly", "Bimestral (cada 2 meses)"),
            ("quarterly", "Trimestral (cada 3 meses)"),
            ("four_monthly", "Cuatrimestral (cada 4 meses)"),
            ("semiannual", "Semestral (cada 6 meses)"),
            ("annual", "Anual"),
            ("custom", "Otra: cada N meses"),
        ],
        string="Periodicidad de pago",
        default="immediate",
        required=True,
        help="Cuándo puede llegarle al comercial una comisión de este "
        "concepto.\n\n"
        "• En cuanto se cobre: entra en el primer recibo posible una vez el "
        "cliente pague. Es lo que hace falta si la nómina es quincenal o "
        "mensual y no se quiere agrupar nada.\n"
        "• Las demás agrupan por bloques de meses contados desde enero, y se "
        "pagan en el mes siguiente al cierre del bloque. Trimestral: las "
        "facturas de enero a marzo se pagan en abril.\n\n"
        "Si al llegar ese mes la factura aún no está cobrada, espera al corte "
        "siguiente.",
    )

    payment_interval = fields.Integer(
        string="Cada cuántos meses",
        default=3,
        help="Solo se usa con la periodicidad «Otra». Número de meses que "
        "agrupa cada bloque de pago.",
    )

    # Meses que agrupa cada periodicidad con nombre. El 0 significa que no
    # agrupa: se paga en cuanto se pueda.
    _MESES_POR_PERIODICIDAD = {
        "immediate": 0,
        "bimonthly": 2,
        "quarterly": 3,
        "four_monthly": 4,
        "semiannual": 6,
        "annual": 12,
    }

    def _payment_months(self):
        """Cada cuántos meses agrupa el pago este concepto. 0 = no agrupa."""
        self.ensure_one()
        if self.payment_frequency == "custom":
            return max(self.payment_interval or 0, 0)
        return self._MESES_POR_PERIODICIDAD.get(self.payment_frequency, 0)

    @api.constrains("payment_frequency", "payment_interval")
    def _check_payment_interval(self):
        for record in self:
            if record.payment_frequency == "custom" and record.payment_interval < 2:
                raise ValidationError(
                    "«Otra: cada N meses» necesita un número de 2 en adelante. "
                    "Para pagar sin agrupar, elija «En cuanto se cobre»."
                )

    # ------------------------------------------------------------------
    # Conceptos que se cobran sobre el margen, y su tramo
    # ------------------------------------------------------------------
    # Estas dos preguntas se hacen desde tres sitios —el aviso de la comisión,
    # la acción que revisa los tramos y la que manda a Borrador—, así que la
    # respuesta vive aquí, en el concepto, en lugar de repetida en cada uno. Si
    # mañana cambia la forma de nombrar los tramos, se toca un solo sitio.

    @api.model
    def _margin_concepts(self, pattern="utilidad"):
        """Conceptos cuya comisión debe salir del margen del proyecto.

        Se reconocen por el nombre —los tramos se llaman «Hardware Utilidad
        …»— y también por estar ya en uso en una regla configurada como
        margen, que es lo que los identifica si alguien renombra el concepto
        pero mantiene el cálculo.
        """
        por_nombre = self.search([("name", "ilike", pattern)])
        por_regla = (
            self.env["product.commission.line"]
            .search([("application_method", "=", "margin")])
            .parameter_id
        )
        return por_nombre | por_regla

    def _utility_range(self):
        """El tramo de utilidad que el concepto lleva en su propio nombre.

        «Hardware Utilidad 20-50M» son veinte a cincuenta millones y «100M+» de
        cien en adelante. Un concepto sin tramo en el nombre devuelve ``None``:
        no se adivina.
        """
        self.ensure_one()
        nombre = self.name or ""
        rango = re.search(r"(\d+)\s*-\s*(\d+)\s*M", nombre)
        if rango:
            return (
                float(rango.group(1)) * 1_000_000,
                float(rango.group(2)) * 1_000_000,
            )
        abierto = re.search(r"(\d+)\s*M\s*\+", nombre)
        if abierto:
            return (float(abierto.group(1)) * 1_000_000, float("inf"))
        return None

    @api.model
    def _range_for_amount(self, amount, concepts=None):
        """Qué concepto de tramo le corresponde a esta utilidad."""
        if concepts is None:
            concepts = self._margin_concepts()
        for concept in concepts:
            tramo = concept._utility_range()
            if tramo and tramo[0] <= amount < tramo[1]:
                return concept
        return self.browse()

    # ------------------------------------------------------------------
    # Comisión mínima del concepto
    # ------------------------------------------------------------------
    # El módulo original ya lleva un mínimo en cada regla de producto
    # (``product.commission.line.minimum_amount``), pero configurarlo ahí
    # obliga a repetirlo en las decenas de reglas que cuelgan del mismo
    # concepto. Este mínimo se declara una sola vez, en el concepto, y vale
    # para todas sus reglas. Cuando los dos existen manda el más alto.
    #
    # Lo pidieron Recursos Humanos, Yeny y Xilean el 29-09-2026: soporte,
    # instalación e implementación no bajan de 50.000 pesos.

    minimum_amount = fields.Monetary(
        string="Comisión mínima",
        currency_field="minimum_currency_id",
        help="Suelo de la comisión de este concepto. Si el cálculo sale por "
        "debajo, se sube hasta aquí.\n\n"
        "Se aplica a todas las reglas de producto que usen este parámetro, "
        "así que no hace falta repetirlo en cada una. Si una regla lleva "
        "además su propio mínimo, se usa el mayor de los dos.\n\n"
        "Dejarlo en cero es no tener mínimo.",
    )

    minimum_currency_id = fields.Many2one(
        comodel_name="res.currency",
        string="Moneda del mínimo",
        default=lambda self: self.env.company.currency_id,
        help="Moneda en la que está expresado el mínimo. Hace falta porque se "
        "factura en pesos, dólares y bolívares: un mínimo de 50.000 pensado "
        "en pesos no puede aplicarse tal cual a una factura en dólares.",
    )

    # El alcance del suelo se acordó explícitamente, y en sentido contrario a
    # como estaba implementado hasta el 29-09-2026. Se deja como opción, y no
    # como una constante, porque es justo la clase de decisión que se
    # reconsidera: quien la cambie no debería tener que tocar código.
    minimum_scope = fields.Selection(
        selection=[
            ("total", "Sobre el total a repartir"),
            ("employee", "Por comercial"),
        ],
        string="El mínimo aplica",
        default="total",
        required=True,
        help="Sobre qué importe se mide el mínimo en los conceptos que se "
        "reparten entre el equipo.\n\n"
        "• Sobre el total a repartir: la comisión del concepto sube hasta el "
        "mínimo y luego se divide. Con cinco comerciales y un mínimo de "
        "50.000, la factura paga 50.000 y a cada uno le llegan 10.000.\n"
        "• Por comercial: cada uno cobra al menos el mínimo, así que la "
        "factura acaba pagando el mínimo multiplicado por el número de "
        "comerciales. Con el mismo ejemplo, 250.000.\n\n"
        "En los conceptos que no se reparten las dos opciones dan lo mismo.",
    )

    def _minimum_in(self, currency, company, date):
        """El mínimo de este concepto, ya en la moneda que se pide.

        Devuelve ``0.0`` si no hay mínimo configurado. Convertir aquí —y no en
        quien lo usa— mantiene en un solo sitio la parte delicada: el mínimo
        vive en su propia moneda y la comisión en la de la factura.
        """
        self.ensure_one()
        if not self.minimum_amount:
            return 0.0
        origen = self.minimum_currency_id
        if not origen or not currency or origen == currency:
            return self.minimum_amount
        return origen._convert(self.minimum_amount, currency, company, date)

    # ------------------------------------------------------------------
    # El porcentaje, a la vista
    # ------------------------------------------------------------------
    # Tres parámetros se llaman «Año 1» y aplican 1%, 5% y 10%. El nombre no lo
    # dice, así que al elegir en el desplegable no hay forma de saber cuál es
    # cuál: en septiembre eso costó 1.126.550,65 en una sola nómina.
    #
    # Se resuelve donde ocurre el error, que es el momento de elegir: el
    # nombre que se ve en cualquier desplegable, etiqueta o lista lleva la
    # tarifa detrás. Los nombres guardados no se tocan, así que nada de lo que
    # ya existe cambia de identidad.

    @api.model
    def _tarifas_por_parametro(self, ids=None):
        """Las tarifas distintas que aplica cada parámetro, como texto.

        Una consulta para todo el lote: ``display_name`` se calcula cada vez
        que se pinta un desplegable, así que no puede costar una búsqueda por
        fila.
        """
        if not ids:
            return {}
        self.env.cr.execute(
            """
            SELECT parameter_id, calculation_method, percentage
              FROM product_commission_line
             WHERE parameter_id IN %s
          GROUP BY 1, 2, 3
            """,
            (tuple(ids),),
        )
        crudo = {}
        for parametro, metodo, porcentaje in self.env.cr.fetchall():
            crudo.setdefault(parametro, set()).add(
                "monto fijo" if metodo == "fixed" else porcentaje or 0.0
            )

        etiquetas = {}
        for parametro, valores in crudo.items():
            numeros = sorted(v for v in valores if not isinstance(v, str))
            partes = [
                ("%g" % v).replace(".", ",") + "%" for v in numeros if v
            ]
            if "monto fijo" in valores:
                partes.append("monto fijo")
            if partes:
                etiquetas[parametro] = " · ".join(partes)
        return etiquetas

    @api.depends("name")
    def _compute_display_name(self):
        etiquetas = self._tarifas_por_parametro(self.ids)
        for registro in self:
            tarifa = etiquetas.get(registro.id)
            registro.display_name = (
                "%s  ·  %s" % (registro.name, tarifa) if tarifa else registro.name
            )

    rate_summary = fields.Char(
        string="Tarifa",
        compute="_compute_rate_summary",
        help="Porcentajes que aplica este parámetro en las reglas de producto "
        "que lo usan. Si salen varios, es que no tiene una tarifa única.",
    )

    def _compute_rate_summary(self):
        etiquetas = self._tarifas_por_parametro(self.ids)
        for registro in self:
            registro.rate_summary = etiquetas.get(registro.id) or "sin tarifa"
