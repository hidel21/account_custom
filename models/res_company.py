import logging

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Fuente de la tasa del bolívar
# ---------------------------------------------------------------------------
# dolarapi.com publica la tasa oficial del BCV en JSON, sin clave y con
# certificado válido. Se prefiere a leer la web del propio BCV por dos motivos
# concretos, los dos comprobados: el BCV sirve una cadena de certificados
# incompleta —habría que saltarse la verificación TLS para leerlo— y su tasa
# solo está en el HTML de la portada, que cambia cuando les apetece.
#
# La fuente está aislada aquí para que cambiarla sea tocar estas constantes.
DOLARAPI_ACTUAL = "https://ve.dolarapi.com/v1/dolares"
# «oficial» es la del Banco Central; «paralelo» es el mercado. Para nóminas se
# usa la oficial, que es la que reconoce la contabilidad.
DOLARAPI_FUENTE = "oficial"


class ResCompany(models.Model):
    _inherit = "res.company"

    currency_provider = fields.Selection(
        selection_add=[("bcv", "[VE] Banco Central de Venezuela")],
        # «set null» y no «set default»: el campo del core es calculado y no
        # tiene valor por defecto, así que al desinstalar este módulo la
        # compañía se queda sin proveedor en lugar de con uno inventado.
        ondelete={"bcv": "set null"},
    )

    commission_history_company_ids = fields.Many2many(
        comodel_name="res.company",
        relation="res_company_commission_history_rel",
        column1="company_id",
        column2="history_company_id",
        string="Compañías de las que hereda el histórico",
        help="Para cuando el negocio siguió en otra sociedad y los clientes "
        "vinieron con él.\n\n"
        "El periodo y el año de relación de un cliente se cuentan sobre las "
        "facturas de una compañía. Si la facturación se trasladó a una "
        "sociedad nueva, sus clientes de siempre aparecen como recién "
        "llegados y se les aplica la tarifa del primer año.\n\n"
        "Indicando aquí la sociedad anterior, sus facturas siguen contando. "
        "El enlace funciona en los dos sentidos: basta declararlo en una de "
        "las dos.\n\n"
        "No mezcla contabilidad: solo afecta a en qué orden se numeran las "
        "facturas de cada cliente.",
    )

    def _commission_history_group(self):
        """Compañías cuyo histórico de cliente se cuenta junto al de esta.

        La relación se lee en los dos sentidos a propósito. Declararla solo en
        una de las dos sociedades y que funcionara a medias —el histórico
        visible desde la nueva pero no desde la vieja— daría dos numeraciones
        distintas para el mismo cliente, que es peor que no tener ninguna.
        """
        self.ensure_one()
        inversas = self.sudo().search(
            [("commission_history_company_ids", "in", self.ids)]
        )
        return self | self.commission_history_company_ids | inversas

    def _parse_bcv_data(self, available_currencies):
        """Tasa oficial del bolívar, publicada por el Banco Central de Venezuela.

        Devuelve lo que espera ``update_currency_rates``: un diccionario de
        código de moneda a ``(tasa, fecha)``, todas referidas a una misma base.
        Aquí la base es el dólar, que es como se publica.

        Se lee de dolarapi.com y no de la web del BCV: misma tasa oficial, pero
        en JSON, con certificado válido y con una forma estable. Leer el HTML
        del BCV obligaba a saltarse la verificación TLS, y eso en un dato con el
        que se pagan nóminas no compensa.
        """
        respuesta = requests.get(DOLARAPI_ACTUAL, timeout=20)
        respuesta.raise_for_status()

        oficial = next(
            (
                fila
                for fila in respuesta.json()
                if fila.get("fuente") == DOLARAPI_FUENTE
            ),
            None,
        )
        if not oficial or not oficial.get("promedio"):
            raise UserError(
                _(
                    "La fuente de tasas de Venezuela no devolvió la tasa "
                    "oficial. Si el problema persiste, revise el formato de la "
                    "respuesta en account_custom/models/res_company.py."
                )
            )

        bolivares_por_dolar = float(oficial["promedio"])
        fecha = (oficial.get("fechaActualizacion") or "")[:10] or fields.Date.to_string(
            fields.Date.context_today(self)
        )
        _logger.info(
            "account_custom: BCV — 1 USD = %s VES al %s", bolivares_por_dolar, fecha
        )
        return {
            "USD": (1.0, fecha),
            "VES": (bolivares_por_dolar, fecha),
        }

    @api.model
    def migrar_bolivar_a_ves(self):
        """Pasa la contabilidad venezolana de VEF a VES sin tocar los asientos.

        **Por qué no se hace por el camino obvio.** Cambiar
        ``company.currency_id`` está prohibido por Odoo en cuanto hay apuntes
        contables, y con razón: cambiar de registro de moneda no reconvierte los
        importes, solo cambia con qué unidad se leen. Mil bolívares fuertes
        pasarían a leerse como mil bolívares, que es otra cantidad.

        **Lo que se hace en su lugar.** Los importes que hay en la base ya son
        bolívares actuales; lo que está mal es la etiqueta, heredada de cuando
        se creó la compañía. Así que se renombra el registro de moneda que ya
        está en uso —mismo id, mismos asientos, mismos importes— y se aparta el
        registro VES vacío que Odoo trae de fábrica.

        No se pone en ningún menú a propósito: es una operación de una vez, con
        copia de seguridad delante. Se lanza desde el intérprete:

            env['res.company'].migrar_bolivar_a_ves()

        Devuelve un resumen de lo que hizo. Si ya está migrado, no hace nada.
        """
        Moneda = self.env["res.currency"].with_context(active_test=False)
        vef = Moneda.search([("name", "=", "VEF")], limit=1)
        if not vef:
            return {"estado": "ya migrado o no aplica", "cambios": 0}

        asientos = self.env["account.move"].search_count(
            [("currency_id", "=", vef.id)]
        )
        ves_vacio = Moneda.search([("name", "=", "VES")], limit=1)

        if ves_vacio:
            if self.env["account.move"].search_count(
                [("currency_id", "=", ves_vacio.id)]
            ):
                raise UserError(
                    _(
                        "Hay asientos contables en las dos monedas, VEF y VES. "
                        "Fusionarlas no es un renombrado: hay que decidir qué "
                        "hacer con cada asiento. Esta operación no sigue."
                    )
                )
            # Las tasas ya cargadas en el registro vacío se llevan al que se
            # queda, para no perderlas.
            self.env["res.currency.rate"].search(
                [("currency_id", "=", ves_vacio.id)]
            ).currency_id = vef.id
            # El nombre está limitado a tres caracteres, así que el registro
            # que se aparta necesita un código corto que no choque.
            ves_vacio.write({"name": "VZ0", "active": False})
            self.env.flush_all()

        vef.write(
            {
                "name": "VES",
                "symbol": "Bs",
                "currency_unit_label": "Bolívar",
                "active": True,
            }
        )
        self.env.flush_all()

        _logger.info(
            "account_custom: bolívar migrado a VES. %s asiento(s) conservan sus "
            "importes; solo cambia la etiqueta de la moneda.",
            asientos,
        )
        return {"estado": "migrado", "asientos": asientos}
