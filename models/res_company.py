import datetime
import logging
import re

import requests

from odoo import _, fields, models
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
