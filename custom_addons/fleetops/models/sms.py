import logging
import urllib.parse

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class FleetopsSms(models.Model):
    _name = 'fleetops.sms'
    _description = 'Queued SMS'
    _order = 'id desc'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    shipment_id = fields.Many2one('fleetops.shipment', ondelete='set null')
    phone = fields.Char(required=True)
    body = fields.Text(required=True)
    state = fields.Selection([('queued', 'Queued'), ('sent', 'Sent'), ('failed', 'Failed')], default='queued', index=True)
    tries = fields.Integer(default=0)
    error = fields.Char()
    sent_at = fields.Datetime()

    @api.model
    def _queue(self, company, phone, body, shipment=None):
        cfg = self.env['fleetops.proof.config']._for_company(company)
        number = (phone or '').replace(' ', '').replace('-', '')
        if cfg.sms_country_code and number and not number.startswith('+'):
            number = cfg.sms_country_code.strip() + number.lstrip('0')
        return self.sudo().create({'company_id': company.id, 'shipment_id': shipment.id if shipment else False,
                                   'phone': number, 'body': body})

    def _send_one(self):
        import requests
        self.ensure_one()
        cfg = self.env['fleetops.proof.config']._for_company(self.company_id)
        if cfg.sms_mode == 'twilio':
            r = requests.post('https://api.twilio.com/2010-04-01/Accounts/%s/Messages.json' % cfg.twilio_sid,
                              data={'To': self.phone, 'From': cfg.twilio_from, 'Body': self.body},
                              auth=(cfg.twilio_sid, cfg.twilio_token), timeout=15)
        else:
            url = (cfg.sms_url or '').replace('{to}', urllib.parse.quote(self.phone)).replace('{text}', urllib.parse.quote(self.body))
            headers = {'Authorization': 'Bearer %s' % cfg.sms_token} if cfg.sms_token else {}
            if cfg.sms_http_method == 'POST':
                r = requests.post(url, data={'to': self.phone, 'text': self.body}, headers=headers, timeout=15)
            else:
                r = requests.get(url, headers=headers, timeout=15)
        r.raise_for_status()

    @api.model
    def _cron_send(self):
        Config = self.env['fleetops.proof.config']
        for sms in self.sudo().search([('state', '=', 'queued'), ('tries', '<', 3)], limit=50):
            if not Config._for_company(sms.company_id).sms_enabled:
                continue
            try:
                sms._send_one()
                sms.write({'state': 'sent', 'sent_at': fields.Datetime.now(), 'error': False, 'tries': sms.tries + 1})
            except Exception as exc:
                tries = sms.tries + 1
                _logger.warning('SMS %s failed: %s', sms.id, exc)
                sms.write({'tries': tries, 'error': str(exc)[:200], 'state': 'failed' if tries >= 3 else 'queued'})
