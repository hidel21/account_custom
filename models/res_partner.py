from odoo import api, fields, models


class ResPartner(models.Model):
    """Marca a los clientes que facturan por cuenta de otros.

    Intelli Next vende a través de integradores —Synergy, Chain Digital, Ideas
    Control— que a su vez atienden a sus propios clientes: Crepes & Waffles,
    Mac y demás. La factura se emite al integrador, porque es quien paga, pero
    el servicio es de un cliente final concreto y el negocio se cuenta por él.

    Sin distinguirlos, todas las facturas de un integrador son del mismo
    cliente a ojos del sistema: SINERGY salía por el mes 126 de licenciamiento
    cuando cada uno de sus clientes finales va por el suyo, y la facturación no
    se podía abrir por cliente final.

    La marca no se mantiene a mano. La pone la primera factura contabilizada
    que indique un cliente final distinto, de modo que un integrador nuevo
    funcione el primer día sin que nadie lo dé de alta. Ver
    ``account.move._learn_integrators``.
    """

    _inherit = "res.partner"

    commission_is_integrator = fields.Boolean(
        string="Integrador",
        help="Este cliente factura por cuenta de terceros, así que en sus "
        "facturas el cliente final es obligatorio. Es ese cliente —no el "
        "integrador— el que cuenta para el periodo de licenciamiento y para "
        "el desglose de facturación.\n\n"
        "Normalmente no hay que tocarla: se marca sola la primera vez que se "
        "contabiliza una factura suya indicando un cliente final distinto. "
        "Marcarla a mano sirve para exigirlo ya desde la primera factura; "
        "desmarcarla, para deshacer un error.",
    )

    # Facturas en las que este contacto es el cliente final, se le facture a
    # él directamente o a través de un integrador. Es lo que permite abrir la
    # facturación por cliente final desde su propia ficha.
    commission_end_customer_move_ids = fields.One2many(
        comodel_name="account.move",
        inverse_name="commission_client_id",
        string="Facturas como cliente final",
    )

    @api.onchange("commission_is_integrator")
    def _onchange_commission_is_integrator(self):
        """Avisa de lo que va a cambiar al marcarlo a mano."""
        if self.commission_is_integrator and self._origin.id:
            facturas = self.env["account.move"].search_count(
                [
                    ("commercial_partner_id", "=", self._origin.id),
                    ("move_type", "=", "out_invoice"),
                    ("state", "=", "posted"),
                ]
            )
            if facturas:
                return {
                    "warning": {
                        "title": "Sus facturas antiguas se quedan sin cliente final",
                        "message": (
                            "%s tiene %s factura(s) ya contabilizadas. Seguirán "
                            "contando como si el cliente final fuese el propio "
                            "integrador hasta que se les rellene el campo "
                            "«Cliente final».\n\n"
                            "Las nuevas ya no se podrán contabilizar sin él."
                            % (self.name or "Este contacto", facturas)
                        ),
                    }
                }
