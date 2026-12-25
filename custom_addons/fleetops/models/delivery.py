import uuid

from odoo.exceptions import AccessError
from odoo import api, fields, models


class FleetopsProofConfig(models.Model):
    _name = 'fleetops.proof.config'
    _description = 'Delivery Proof Settings'

    name = fields.Char(default='Settings')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    require_signature = fields.Boolean(string='Signature', default=True)
    require_photo = fields.Boolean(string='Photo of the delivered cargo', default=True)
    require_name = fields.Boolean(string='Recipient name', default=True)
    require_phone = fields.Boolean(string='Recipient phone number')
    require_barcode = fields.Boolean(string='Barcode / reference scan')
    tracking_mode = fields.Selection([
        ('off', 'Off'), ('phone', "Drivers' phones"), ('tracker', 'External GPS trackers')],
        string='Location tracking', default='off', required=True)
    tracker_token = fields.Char(string='Tracker access key', copy=False, groups='fleetops.group_fleetops_owner',
                                help='External trackers send this key with every position update.')
    notify_customers = fields.Boolean(string='Email customers about shipment progress', default=True)
    avg_speed_kmh = fields.Float(string='Average speed for arrival estimates (km/h)', default=35.0)
    stop_minutes = fields.Integer(string='Time spent at each stop, for estimates (minutes)', default=15)
    route_history_days = fields.Integer(string='Keep route history for (days)', default=30)
    sms_enabled = fields.Boolean(string='Send SMS to customers')
    sms_mode = fields.Selection([('twilio', 'Twilio'), ('http', 'Other provider (HTTP)')], string='SMS provider', default='twilio')
    sms_country_code = fields.Char(string='Country code for numbers without +', help='For example +977. Leave empty to send numbers exactly as typed.')
    twilio_sid = fields.Char(string='Twilio account SID', groups='fleetops.group_fleetops_owner')
    twilio_token = fields.Char(string='Twilio auth token', groups='fleetops.group_fleetops_owner')
    twilio_from = fields.Char(string='Twilio sender number')
    sms_url = fields.Char(string='Provider URL', groups='fleetops.group_fleetops_owner', help='Put {to} and {text} where the phone number and message go.')
    sms_http_method = fields.Selection([('GET', 'GET'), ('POST', 'POST')], string='Provider method', default='GET')
    sms_token = fields.Char(string='Provider access token (sent as Bearer)', groups='fleetops.group_fleetops_owner')
    overrun_cap_pct = fields.Float(string='Late charge cap (% of estimate)', default=20.0,
                                   help='A late delivery can add at most this percentage of the estimated cost.')
    overrun_grace_minutes = fields.Integer(string='Late grace period (minutes)', default=30,
                                           help='Deliveries this late or less are never charged.')

    online_payment = fields.Selection([
        ('off', 'No'), ('delivered', 'Yes, after delivery'), ('confirmed', 'Yes, as soon as the trip is confirmed')],
        string='Customers can pay online', default='off', required=True)

    @api.model
    def _for_company(self, company):
        rec = self.sudo().search([('company_id', '=', company.id)], limit=1)
        if not rec:
            rec = self.sudo().create({'company_id': company.id})
        if not rec.tracker_token:
            rec.tracker_token = uuid.uuid4().hex
        return rec

    def action_new_tracker_token(self):
        if not self.env.su and not self.env.user.has_group('fleetops.group_fleetops_owner'):
            raise AccessError("Only a Company Owner can change the tracker key.")
        for rec in self:
            rec.tracker_token = uuid.uuid4().hex
