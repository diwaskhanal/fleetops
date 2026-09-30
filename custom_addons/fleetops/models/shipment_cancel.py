from markupsafe import escape

from odoo import fields, models
from odoo.exceptions import UserError

from .shipment import CANCEL_REASONS


class FleetopsShipmentCancel(models.TransientModel):
    _name = 'fleetops.shipment.cancel'
    _description = 'Cancel Shipment'

    shipment_id = fields.Many2one('fleetops.shipment', required=True)
    reason = fields.Selection(CANCEL_REASONS, string='Reason', required=True)
    note = fields.Text(string='Details')

    def action_confirm_cancel(self):
        self.ensure_one()
        if self.reason == 'other' and not (self.note or '').strip():
            raise UserError("Please describe the reason when you choose 'Other'.")
        shipment = self.shipment_id
        shipment.with_context(cancel_via_wizard=True).write({
            'status': 'cancelled',
            'cancel_reason': self.reason,
            'cancel_note': self.note,
            'cancelled_by': self.env.user.id,
            'cancelled_at': fields.Datetime.now(),
        })
        label = dict(CANCEL_REASONS).get(self.reason)
        body = "Shipment cancelled. Reason: %s." % escape(label)
        if self.note:
            body += " %s" % escape(self.note)
        shipment.message_post(body=body)
        return {'type': 'ir.actions.act_window_close'}
