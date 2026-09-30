"""Pasa a la casilla las facturas que se autoindicaron como cliente final.

Entre que se admitió «cliente final = el mismo cliente» y que apareció la
casilla «Es para el propio cliente», quien facturó usó la única vía que había:
elegirse a sí mismo en el desplegable. Significa lo mismo, pero deja el campo
diciendo dos cosas distintas según la factura.

Se unifica: el desplegable responde «es para otro» y la casilla responde «es
para él». El cliente a efectos de comisión no cambia en ninguna de las dos, así
que no se mueve ninguna secuencia ni ninguna cifra.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(
        """
        UPDATE account_move m
           SET commission_direct_customer = TRUE,
               commission_end_customer_id = NULL
          FROM res_partner f
         WHERE f.id = m.commission_end_customer_id
           AND COALESCE(f.commercial_partner_id, f.id) = m.commercial_partner_id
        """
    )
    _logger.info(
        "account_custom: %s factura(s) pasan de «cliente final = él mismo» a la "
        "casilla de cliente directo.",
        cr.rowcount,
    )
