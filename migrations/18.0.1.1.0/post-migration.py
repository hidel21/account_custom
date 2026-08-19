from odoo.addons.account_custom.hooks import fill_year_conditions


def migrate(cr, version):
    """Rellena la condición de año en las instalaciones ya existentes.

    El ``post_init_hook`` solo corre al instalar, así que sin esto los
    parámetros de una base que ya tenía el módulo se quedarían sin condición y
    ni el aviso ni la sugerencia harían nada.
    """
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    fill_year_conditions(env)
