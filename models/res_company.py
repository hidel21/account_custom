import datetime
import logging
import re

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Fuente de la tasa del bolívar
# ---------------------------------------------------------------------------
# El Banco Central de Venezuela publica la tasa oficial en la portada de su web.
# No hay servicio de datos, así que se lee de la página. Está aislado en estas
# dos constantes para que cambiar de fuente sea tocar aquí y nada más.
BCV_URL = "https://www.bcv.org.ve/"
BCV_PATRON = r'id="dolar".*?<strong[^>]*>\s*([\d.,]+)\s*</strong>'

# La web del BCV envía una cadena de certificados incompleta: falta el
# intermedio, así que ni el almacén del sistema ni el de Python la validan.
# Comprobado con openssl: el certificado en sí es válido (vence en 11-2026), lo
# que falla es la cadena que sirve el servidor.
#
# Saltarse la verificación abre la puerta a que alguien en medio devuelva otra
# tasa, y con ella se pagan nóminas. Se asume a conciencia y acotado a este
# único dominio, porque la alternativa es no tener tasa del bolívar. Si el BCV
# arregla su cadena, basta con poner esto a True.
BCV_VERIFICAR_SSL = False


class ResCompany(models.Model):
    _inherit = "res.company"

    currency_provider = fields.Selection(
        selection_add=[("bcv", "[VE] Banco Central de Venezuela")],
        # «set null» y no «set default»: el campo del core es calculado y no
        # tiene valor por defecto, así que al desinstalar este módulo la
        # compañía se queda sin proveedor en lugar de con uno inventado.
        ondelete={"bcv": "set null"},
    )

    def _parse_bcv_data(self, available_currencies):
        """Tasa oficial del bolívar, leída de la portada del BCV.

        Devuelve lo que espera ``update_currency_rates``: un diccionario de
        código de moneda a ``(tasa, fecha)``, todas referidas a una misma base.
        Aquí la base es el dólar, que es como el BCV publica.

        Solo trae el día publicado. El bolívar no tiene serie histórica
        accesible por esta vía, así que el histórico de esta moneda hay que
        cargarlo aparte o dejar que se vaya construyendo día a día.
        """
        respuesta = requests.get(BCV_URL, timeout=20, verify=BCV_VERIFICAR_SSL)
        respuesta.raise_for_status()
        texto = respuesta.content.decode("utf-8", errors="ignore")

        encontrado = re.search(BCV_PATRON, texto, re.S)
        if not encontrado:
            raise UserError(
                _(
                    "No se encontró la tasa del dólar en la página del Banco "
                    "Central de Venezuela. Es probable que hayan cambiado el "
                    "formato de la página: hay que revisar el patrón de lectura "
                    "en account_custom/models/res_company.py."
                )
            )

        # El BCV escribe «791,66670000»: coma decimal y punto de millares.
        bolivares_por_dolar = float(
            encontrado.group(1).replace(".", "").replace(",", ".")
        )
        if bolivares_por_dolar <= 0:
            raise UserError(
                _("El Banco Central de Venezuela devolvió una tasa no válida: %s")
                % encontrado.group(1)
            )

        fecha = fields.Date.to_string(fields.Date.context_today(self))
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
