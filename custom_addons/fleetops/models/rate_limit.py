import hashlib
import hmac
from datetime import timedelta

from odoo import api, fields, models


class FleetopsRateLimit(models.Model):
    """Counts attempts on public pages. Visitors are stored as a keyed hash, never as an address."""
    _name = 'fleetops.rate.limit'
    _description = 'Public Page Attempt Counter'

    key = fields.Char(required=True)
    window_start = fields.Datetime(required=True, index=True)
    hits = fields.Integer(default=0)

    _key_window_unique = models.Constraint('UNIQUE(key, window_start)', 'One counter per visitor and time window.')

    @api.model
    def _allow(self, purpose, who, limit, minutes):
        """Count one attempt. False once there were more than `limit` in the current window."""
        now = fields.Datetime.now()
        seconds = minutes * 60
        start = now - timedelta(seconds=int(now.timestamp()) % seconds, microseconds=now.microsecond)
        secret = self.env['ir.config_parameter'].sudo().get_param('database.secret') or 'fleetops'
        key = '%s:%s' % (purpose, hmac.new(secret.encode(), str(who).encode(), hashlib.sha256).hexdigest()[:32])
        self.env.cr.execute("""
            INSERT INTO fleetops_rate_limit (key, window_start, hits) VALUES (%s, %s, 1)
            ON CONFLICT (key, window_start) DO UPDATE SET hits = fleetops_rate_limit.hits + 1
            RETURNING hits""", (key, start))
        return self.env.cr.fetchone()[0] <= limit

    @api.autovacuum
    def _gc_old_counters(self):
        self.sudo().search([('window_start', '<', fields.Datetime.now() - timedelta(days=1))]).unlink()
