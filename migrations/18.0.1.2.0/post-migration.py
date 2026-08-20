from odoo.addons.account_custom.hooks import fill_period_flags


def migrate(cr, version):
    """Marca las tarifas de licenciamiento en instalaciones ya existentes.

    A partir de esta versión el periodo solo cuenta las facturas que llevan
    licenciamiento, y eso se decide con la casilla que rellena esta función.
    """
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    fill_period_flags(env)
