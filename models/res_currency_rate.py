import datetime
import logging
import re

import requests

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

# Series históricas. Cada una en su constante para que cambiar de fuente sea
# tocar una línea.
#
# El Banco Central Europeo publica desde 1999 y cubre 41 monedas, entre ellas
# dólar y peso mexicano, pero NO el peso colombiano ni el bolívar.
ECB_HISTORICO = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml"
# El peso colombiano viene de la TRM del Banco de la República, publicada como
# datos abiertos del Estado colombiano.
TRM_HISTORICO = "https://www.datos.gov.co/resource/32sa-8pi3.json"
# El bolívar tampoco lo publica el BCE. dolarapi.com sirve la serie de la tasa
# oficial del BCV desde enero de 2023, en JSON y sin clave.
VES_HISTORICO = "https://ve.dolarapi.com/v1/historicos/dolares"
VES_FUENTE = "oficial"


class ResCurrencyRate(models.Model):
    """Carga de series históricas de tasas de cambio.

    El proveedor que trae Odoo actualiza **el día de hoy**: sirve para que las
    tasas no se queden atrás, pero no para valorar una comisión de hace ocho
    meses. Y las comisiones se convierten con la tasa del día de su factura, así
    que sin histórico no hay forma de calcularlas bien hacia atrás.
    """

    _inherit = "res.currency.rate"

    # ------------------------------------------------------------------
    # Utilidades comunes
    # ------------------------------------------------------------------

    def _guardar_serie(self, moneda, serie, company):
        """Escribe una serie {fecha: tasa} sin duplicar lo que ya existe.

        La tasa que Odoo guarda es «cuántas unidades de esta moneda vale una de
        la moneda de la compañía», y por eso cada compañía necesita su propia
        serie: la misma tasa entre dólar y peso se escribe distinta según desde
        dónde se mire.
        """
        # Las fechas guardadas vienen como objetos date y las de la serie como
        # texto. Sin igualar el formato, la comprobación de duplicados no
        # detecta nada y la base rechaza la inserción.
        existentes = {
            fields.Date.to_string(fecha)
            for fecha in self.search(
                [
                    ("currency_id", "=", moneda.id),
                    ("company_id", "=", company.id),
                ]
            ).mapped("name")
        }
        nuevas = [
            {
                "currency_id": moneda.id,
                "company_id": company.id,
                "name": fecha,
                "rate": tasa,
            }
            for fecha, tasa in serie.items()
            if fecha not in existentes and tasa > 0
        ]
        if nuevas:
            self.create(nuevas)
        return len(nuevas)

    # ------------------------------------------------------------------
    # Las fuentes
    # ------------------------------------------------------------------

    def _serie_ecb(self, desde):
        """Serie diaria del BCE, en euros por unidad de cada moneda.

        Devuelve ``{código: {fecha: unidades por euro}}``. El propio euro no
        aparece en el fichero porque es la base; se añade como 1.
        """
        respuesta = requests.get(ECB_HISTORICO, timeout=120)
        respuesta.raise_for_status()
        texto = respuesta.content.decode("utf-8", errors="ignore")

        series = {}
        # El fichero es un XML de 8 MB con un <Cube time="..."> por día y dentro
        # un <Cube currency="..." rate="..."> por moneda. Se recorre con una
        # expresión regular en lugar de construir el árbol entero, que para este
        # tamaño es varias veces más lento y no aporta nada.
        # El BCE escribe los atributos con comillas dobles; se aceptan las dos
        # por si algún día cambian, que no cuesta nada.
        for dia in re.finditer(
            r"<Cube\s+time=[\"']([\d-]+)[\"']>(.*?)(?=<Cube\s+time=|</Cube>)",
            texto,
            re.S,
        ):
            fecha = dia.group(1)
            if fecha < desde:
                continue
            series.setdefault("EUR", {})[fecha] = 1.0
            for m in re.finditer(
                r"currency=[\"'](\w{3})[\"']\s+rate=[\"']([\d.]+)[\"']", dia.group(2)
            ):
                series.setdefault(m.group(1), {})[fecha] = float(m.group(2))
        return series

    def _serie_ves(self, desde):
        """Serie diaria del bolívar: bolívares por dólar, tasa oficial del BCV.

        La API devuelve también el mercado paralelo. Para nóminas se usa la
        oficial, que es la que reconoce la contabilidad.
        """
        respuesta = requests.get(VES_HISTORICO, timeout=60)
        respuesta.raise_for_status()
        serie = {}
        for fila in respuesta.json():
            if fila.get("fuente") != VES_FUENTE:
                continue
            fecha = (fila.get("fecha") or "")[:10]
            promedio = fila.get("promedio")
            if fecha >= desde and promedio:
                serie[fecha] = float(promedio)
        return serie

    def _serie_trm(self, desde):
        """Serie diaria de la TRM colombiana: pesos por dólar."""
        respuesta = requests.get(
            TRM_HISTORICO,
            params={"$limit": 50000, "$where": "vigenciadesde >= '%sT00:00:00.000'" % desde},
            timeout=120,
        )
        respuesta.raise_for_status()
        serie = {}
        for fila in respuesta.json():
            fecha = fila["vigenciadesde"][:10]
            serie[fecha] = float(fila["valor"])
        return serie

    # ------------------------------------------------------------------
    # La carga
    # ------------------------------------------------------------------

    def _cron_cargar_historico(self, desde="2024-01-01"):
        """Trae el histórico de todas las monedas en uso, para cada compañía.

        Se apoya en dos fuentes porque ninguna cubre todo: el Banco Central
        Europeo para las monedas internacionales y la TRM del Banco de la
        República para el peso colombiano, y dolarapi.com para la tasa oficial
        del BCV.

        Es repetible: lo que ya está guardado no se vuelve a escribir.
        """
        Moneda = self.env["res.currency"].with_context(active_test=False)
        companias = self.env["res.company"].search([])

        # Qué monedas necesitan tasa. Se mira lo que hay, no una lista fija:
        # la moneda de cada compañía, la de cualquier factura emitida y la de
        # pago de cada comercial. Y se mira **sin filtrar por archivada**: que
        # una moneda esté archivada no impide que haya facturas en ella, y
        # saltársela dejaría esas comisiones sin poder convertir.
        Factura = self.env["account.move"].sudo()
        monedas_en_uso = companias.currency_id
        monedas_en_uso |= Factura.search([]).currency_id
        Empleado = self.env.get("hr.employee")
        if Empleado is not None and "commission_currency_id" in Empleado._fields:
            monedas_en_uso |= Empleado.sudo().search([]).commission_currency_id
        # Y las que estén activas aunque todavía no se hayan usado: si alguien
        # se molestó en activar una moneda es porque piensa facturar en ella, y
        # más vale tener sus tasas listas que descubrir el hueco con la primera
        # factura. Odoo trae casi todas archivadas, así que esto no dispara el
        # número: son las que la empresa ha elegido.
        monedas_en_uso |= Moneda.search([("active", "=", True)])

        archivadas = monedas_en_uso.filtered(lambda m: not m.active)
        if archivadas:
            _logger.warning(
                "account_custom: %s está(n) archivada(s) y aun así en uso. Se "
                "les cargan las tasas igual, pero para poder facturar en ellas "
                "hay que activarlas en Contabilidad → Configuración → Divisas.",
                ", ".join(archivadas.mapped("name")),
            )

        _logger.info(
            "account_custom: cargando histórico desde %s para %s: %s",
            desde,
            ", ".join(companias.mapped("name")),
            ", ".join(sorted(monedas_en_uso.mapped("name"))),
        )

        ecb = self._serie_ecb(desde)
        trm = self._serie_trm(desde)
        ves = self._serie_ves(desde)
        _logger.info(
            "account_custom: el BCE trajo %s moneda(s), la TRM %s día(s) y el "
            "bolívar %s día(s).",
            len(ecb),
            len(trm),
            len(ves),
        )

        # Todo se lleva primero a «euros por unidad», que es la base del BCE, y
        # desde ahí a la moneda de cada compañía. El peso colombiano entra por
        # la TRM pasando por el dólar, que sí publica el BCE.
        por_euro = dict(ecb)
        if "USD" in ecb:
            # Tanto el peso colombiano como el bolívar se publican contra el
            # dólar, así que se pasan a euros multiplicando por la serie del
            # dólar, que el BCE sí trae.
            for codigo, serie_usd in (("COP", trm), ("VES", ves)):
                if not serie_usd:
                    continue
                por_euro[codigo] = {
                    fecha: ecb["USD"][fecha] * valor
                    for fecha, valor in serie_usd.items()
                    if fecha in ecb["USD"]
                }

        creadas = 0
        for company in companias:
            base = por_euro.get(company.currency_id.name)
            if not base:
                _logger.warning(
                    "account_custom: sin serie para %s, la moneda de %s. Sus "
                    "tasas no se cargan.",
                    company.currency_id.name,
                    company.name,
                )
                continue
            for moneda in monedas_en_uso:
                if moneda == company.currency_id:
                    continue
                serie_moneda = por_euro.get(moneda.name)
                if not serie_moneda:
                    continue
                # rate = cuántas unidades de «moneda» vale una de la compañía
                serie = {
                    fecha: serie_moneda[fecha] / base[fecha]
                    for fecha in serie_moneda
                    if fecha in base and base[fecha]
                }
                creadas += self._guardar_serie(moneda, serie, company)

        _logger.info("account_custom: %s tasa(s) nuevas guardadas.", creadas)
        self = self.with_context(monedas_archivadas=archivadas.mapped("name"))
        return creadas

    def _cron_actualizar_ves(self):
        """Pone la tasa del bolívar del día en **todas** las compañías.

        El proveedor del BCV, como cualquier proveedor de Odoo, solo sirve a las
        compañías cuya moneda cubre. Pero aquí el bolívar hace falta en todas:
        una comisión facturada en Venezuela puede pagarse a alguien de la
        compañía de Colombia o de Estados Unidos, y sin tasa de VES en esa
        compañía la conversión no se hace.

        Se apoya en la tasa del dólar que cada compañía ya tiene: si en una
        compañía un dólar vale X, y el BCV dice que un dólar son N bolívares,
        entonces en esa compañía un bolívar vale X/N. Así solo hay una lectura
        del BCV y el resto es aritmética.
        """
        companias = self.env["res.company"].search([])
        ves = (
            self.env["res.currency"]
            .with_context(active_test=False)
            .search([("name", "=", "VES")], limit=1)
        )
        if not ves or not ves.active:
            _logger.warning(
                "account_custom: VES no existe o está archivada. Actívela en "
                "Contabilidad → Configuración → Monedas."
            )
            return 0

        datos = companias[:1]._parse_bcv_data(ves)
        bolivares_por_dolar, fecha = datos["VES"]

        creadas = 0
        for company in companias:
            if company.currency_id == ves:
                tasa = 1.0
            elif company.currency_id.name == "USD":
                tasa = bolivares_por_dolar
            else:
                # Cuántos dólares vale una unidad de la moneda de la compañía,
                # según la tasa que ya tiene guardada para ese día.
                usd = self.search(
                    [
                        ("currency_id.name", "=", "USD"),
                        ("company_id", "=", company.id),
                        ("name", "<=", fecha),
                    ],
                    order="name desc",
                    limit=1,
                )
                if not usd or not usd.rate:
                    _logger.warning(
                        "account_custom: %s no tiene tasa de dólar, así que no "
                        "se le puede calcular la del bolívar.",
                        company.name,
                    )
                    continue
                tasa = usd.rate * bolivares_por_dolar
            creadas += self._guardar_serie(ves, {fecha: tasa}, company)

        _logger.info(
            "account_custom: bolívar al %s — 1 USD = %s VES. %s tasa(s) nuevas.",
            fecha,
            bolivares_por_dolar,
            creadas,
        )
        return creadas

    @api.model
    def _cron_tasas_diarias(self, dias=7):
        """Mantiene al día las tasas de todas las monedas en todas las compañías.

        El proveedor que trae Odoo actualiza cada compañía con **su** fuente, y
        ninguna fuente publica todo: el Banco de la República da peso y dólar,
        el Banco Central Europeo no da peso colombiano ni bolívar. Así que una
        compañía colombiana nunca recibiría la tasa del peso mexicano ni la del
        bolívar, y las comisiones facturadas en esas monedas se quedarían sin
        convertir.

        Esto lo cierra: rehace los últimos días con las tres fuentes, para
        todas las monedas en uso y todas las compañías. Se pisa a propósito con
        lo que ya hay —solo escribe lo que falta— y así un día caído se
        recupera solo al siguiente.
        """
        desde = fields.Date.to_string(
            fields.Date.context_today(self) - datetime.timedelta(days=dias)
        )
        creadas = self._cron_cargar_historico(desde=desde)
        _logger.info(
            "account_custom: tasas al día — %s nueva(s) en los últimos %s días.",
            creadas,
            dias,
        )
        return creadas

    @api.model
    def _cron_puesta_al_dia_monedas(self, desde="2024-01-01"):
        """Deja las monedas y las tasas listas, de una vez.

        Encadena las tres cosas que hay que hacer al poner esto en marcha, en
        el único orden en que funcionan:

        1. **Migrar el bolívar a VES**, si todavía está como VEF. Va primero
           porque las tasas se guardan contra un registro de moneda concreto:
           cargarlas antes las dejaría colgando del registro que se va a
           apartar.
        2. **Traer el histórico** de todas las monedas en uso.
        3. **Rehacer la conversión** de las comisiones no liquidadas, que hasta
           ahora no tenían tasa con la que convertirse.

        Las tres son repetibles: la migración no hace nada si ya está hecha, el
        histórico no reescribe lo que ya está, y el recálculo siempre llega al
        mismo resultado. Lanzarla dos veces no rompe nada.
        """
        resumen = {}

        migracion = self.env["res.company"].migrar_bolivar_a_ves()
        resumen["bolivar"] = migracion

        Moneda = self.env["res.currency"].with_context(active_test=False)
        resumen["tasas"] = self._cron_cargar_historico(desde=desde)
        # Una moneda archivada con facturas es un cabo suelto: las tasas se le
        # cargan, pero no se puede facturar en ella hasta activarla.
        # Los mismos sitios que mira la carga, para que el aviso no se quede
        # corto respecto a lo que de verdad se cargó.
        en_uso = (
            self.env["res.company"].search([]).currency_id
            | self.env["account.move"].sudo().search([]).currency_id
        )
        Empleado = self.env.get("hr.employee")
        if Empleado is not None and "commission_currency_id" in Empleado._fields:
            en_uso |= Empleado.sudo().search([]).commission_currency_id
        resumen["archivadas"] = en_uso.filtered(lambda m: not m.active).mapped("name")

        Comision = self.env.get("invoice.commission.line")
        resumen["comisiones"] = (
            Comision._recompute_conversion() if Comision is not None else 0
        )

        _logger.info(
            "account_custom: puesta al día de monedas — bolívar %s, %s tasa(s) "
            "nuevas, %s comisión(es) reconvertidas.",
            migracion.get("estado"),
            resumen["tasas"],
            resumen["comisiones"],
        )
        return resumen
