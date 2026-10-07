"""Fuerza el CASCADE en invoice_commission_detail.invoice_id.

Odoo suele rehacer la clave foránea él solo cuando cambia el `ondelete` del
campo, pero no quiero depender de eso: si no la rehace, el fallo vuelve y no
se nota hasta que alguien intenta borrar una factura. Así que se comprueba y,
si hace falta, se rehace a mano. Es idempotente.

El porqué del cambio está en el propio modelo: con `set null`, borrar una
factura disparaba dos reglas a la vez sobre la misma fila del desglose y la
transacción entera reventaba.
"""

import logging

_logger = logging.getLogger(__name__)

NOMBRE = "invoice_commission_detail_invoice_id_fkey"


def migrate(cr, version):
    if not version:
        return

    cr.execute(
        """
        SELECT con.confdeltype
          FROM pg_constraint con
         WHERE con.conname = %s
           AND con.conrelid = 'invoice_commission_detail'::regclass
        """,
        (NOMBRE,),
    )
    fila = cr.fetchone()
    if not fila:
        _logger.info(
            "account_custom: no existe %s; la crea Odoo al cargar el campo.",
            NOMBRE,
        )
        return

    if fila[0] == "c":
        _logger.info("account_custom: %s ya está en CASCADE.", NOMBRE)
        return

    _logger.info(
        "account_custom: %s está en '%s'; se rehace con CASCADE.",
        NOMBRE,
        fila[0],
    )
    cr.execute(
        'ALTER TABLE invoice_commission_detail DROP CONSTRAINT "%s"' % NOMBRE
    )
    cr.execute(
        'ALTER TABLE invoice_commission_detail '
        'ADD CONSTRAINT "%s" FOREIGN KEY (invoice_id) '
        "REFERENCES account_move(id) ON DELETE CASCADE" % NOMBRE
    )
