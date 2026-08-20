def migrate(cr, version):
    """Devuelve a «Por Liquidar» las comisiones del estado intermedio retirado.

    La versión anterior separaba «Por Cobrar» de «Por Liquidar» según el
    cliente hubiera pagado o no. Al unificarlos, las que quedaron en el estado
    intermedio tienen que volver al que ahora los representa a los dos; si no,
    se quedarían con un valor que ya no existe en la lista y la columna
    saldría vacía.
    """
    cr.execute("""
        UPDATE invoice_commission_line
           SET state = 'calculated'
         WHERE state = 'to_settle'
    """)
