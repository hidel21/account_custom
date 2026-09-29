"""Retira el estado «Fuera de Corte».

Se acordó eliminarlo el 29-09-2026: nunca sumó la comisión al comercial —solo
pintaba la fila de naranja— y obligaba a devolverla a mano a «Por Liquidar»
para poder pagarla.

Hay que moverlas ANTES de que el campo pierda el valor de la lista. Una
comisión guardada con un valor que la selección ya no contempla se lee como
vacía, la columna sale en blanco y los filtros dejan de encontrarla.

A dónde va cada una lo dicen sus fechas, igual que hace la sincronización de
estados del día a día: si ya se liquidó, Liquidada; si el cliente pagó, Por
Liquidar; y si no, Por Cobrar. Así ninguna se queda apartada.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(
        "SELECT count(*) FROM invoice_commission_line WHERE state = 'out_of_cycle'"
    )
    total = cr.fetchone()[0]
    if not total:
        _logger.info("account_custom: no había comisiones en Fuera de Corte.")
        return

    movidas = {}
    for destino, condicion in (
        ("paid", "settlement_date IS NOT NULL"),
        ("client_paid", "payment_date_invoice IS NOT NULL"),
        ("calculated", "TRUE"),
    ):
        cr.execute(
            """
            UPDATE invoice_commission_line
               SET state = %%s
             WHERE state = 'out_of_cycle' AND %s
            """
            % condicion,
            (destino,),
        )
        if cr.rowcount:
            movidas[destino] = cr.rowcount

    _logger.info(
        "account_custom: %s comisión(es) salen de Fuera de Corte — %s.",
        total,
        ", ".join("%s: %s" % (e, n) for e, n in movidas.items()) or "ninguna",
    )
