from datetime import timedelta

from odoo import api, fields, models

KEEP_DAYS = 60


class FleetopsNotice(models.Model):
    """One line of news for one person, shown under the bell.

    What still waits for an answer and new messages are not stored here: the bell counts those live.
    Nobody has direct access. The bell only ever reads the lines of the person who is signed in."""
    _name = 'fleetops.notice'
    _description = 'News for one Person'
    _order = 'id desc'

    user_id = fields.Many2one('res.users', required=True, index=True, ondelete='cascade')
    icon = fields.Char(default='fa-bell-o')
    text = fields.Char(required=True)
    note = fields.Char()
    url = fields.Char(required=True)
    seen = fields.Boolean(default=False)

    @api.model
    def _tell(self, users, icon, text, note, url):
        """Nobody gets news about what they did themselves."""
        self.sudo().create([{'user_id': user.id, 'icon': icon, 'text': text, 'note': note, 'url': url}
                            for user in users.sudo() if user != self.env.user and user.active])

    @api.model
    def _count(self, user, waiting=0):
        """The number on the bell: answers that wait, new messages and new lines."""
        return waiting + sum(self.env['fleetops.chat'].sudo()._unread(user).values()) + self.sudo().search_count([('user_id', '=', user.id), ('seen', '=', False)])

    @api.autovacuum
    def _gc_old(self):
        self.sudo().search([('create_date', '<', fields.Datetime.now() - timedelta(days=KEEP_DAYS))]).unlink()


def route(rec):
    return '%s to %s' % (rec.origin_id.name or '?', rec.destination_id.name or '?')


class FleetopsShipmentNotice(models.Model):
    _inherit = 'fleetops.shipment'

    @api.model_create_multi
    def create(self, vals_list):
        ships = super().create(vals_list)
        ships.sudo().filtered(lambda s: s.status == 'confirmed')._news_for_driver()
        return ships

    def write(self, vals):
        before = {rec.id: (rec.status, rec.driver_id, rec.rating) for rec in self.sudo()} if {'status', 'driver_id', 'rating'} & set(vals) else {}
        done = super().write(vals)
        for rec in self.sudo() if before else ():
            status, driver, rating = before[rec.id]
            if rec.status == 'confirmed' and (status != 'confirmed' or rec.driver_id != driver):
                rec._news_for_driver()
            if rec.driver_id != driver and status == 'confirmed':
                self.env['fleetops.notice']._tell(driver.user_id, 'fa-exchange', 'Somebody else drives this trip now', route(rec), '/fleet/driver')
            if rec.status != status:
                rec._news_about_status(status)
            if rec.rating and not rating:
                people = self.env['res.users'].sudo().search([('share', '=', False), ('company_id', '=', rec.company_id.id)])
                self.env['fleetops.notice']._tell(people.filtered(lambda u: u._get_fleetops_role() in ('owner', 'manager', 'marketing')), 'fa-star-o',
                                                  '%s gave %d of 5 stars' % (rec.customer_id.name, rec.rating), rec.rating_note or route(rec), '/fleet/admin/reviews')
        return done

    def _news_for_driver(self):
        for rec in self:
            self.env['fleetops.notice']._tell(rec.driver_id.user_id, 'fa-truck', 'You have a new trip', route(rec), '/fleet/driver/trip/%d' % rec.id)

    def _news_about_status(self, old):
        self.ensure_one()
        Notice, customer = self.env['fleetops.notice'], self.customer_id.user_id
        words = {'in_transit': ('fa-truck', 'Your delivery is on its way'), 'delivered': ('fa-check-circle-o', 'Your delivery has arrived'),
                 'cancelled': ('fa-times-circle-o', 'Your delivery was cancelled')}.get(self.status)
        if self.status == 'confirmed' and old == 'draft' and not self.env['fleetops.shipment.request'].sudo().search_count([('shipment_id', '=', self.id)], limit=1):
            words = ('fa-calendar-check-o', 'Your delivery is planned')
        if words:
            Notice._tell(customer, *words, route(self), '/fleet/my/shipments/%d' % self.id)
        if self.status == 'cancelled' and old in ('confirmed', 'in_transit'):
            Notice._tell(self.driver_id.user_id, 'fa-times-circle-o', 'A trip was cancelled', route(self), '/fleet/driver/trip/%d' % self.id)


class FleetopsRequestNotice(models.Model):
    _inherit = 'fleetops.shipment.request'

    def write(self, vals):
        before = {rec.id: rec.status for rec in self.sudo()} if 'status' in vals else {}
        done = super().write(vals)
        words = {'approved': ('fa-check-circle-o', 'Your booking was approved'), 'rejected': ('fa-times-circle-o', 'Your booking was declined')}
        for rec in self.sudo() if before else ():
            if rec.status != before[rec.id] and rec.status in words:
                self.env['fleetops.notice']._tell(rec.customer_id.user_id, *words[rec.status], route(rec), '/fleet/my/requests/%d' % rec.id)
        return done


class FleetopsStopNotice(models.Model):
    _inherit = 'fleetops.stop'

    def _decide(self, decision):
        done = super()._decide(decision)
        words = {'skip': 'Skip this stop and drive on', 'return': 'Bring the cargo back', 'wait': 'Please wait at the stop', 'retry': 'Come back to this stop later'}
        rec = self.sudo()
        self.env['fleetops.notice']._tell(rec.shipment_id.driver_id.user_id, 'fa-reply', words[decision], rec.location_id.name, '/fleet/driver/trip/%d' % rec.shipment_id.id)
        return done


class FleetopsInspectionNotice(models.Model):
    _inherit = 'fleetops.inspection'

    def write(self, vals):
        before = {rec.id: rec.decision for rec in self.sudo()} if 'decision' in vals else {}
        done = super().write(vals)
        for rec in self.sudo() if before else ():
            if before[rec.id] == 'pending' and rec.decision != 'pending':
                text = 'You may drive with this vehicle' if rec.decision == 'overridden' else 'Do not drive with this vehicle'
                self.env['fleetops.notice']._tell(rec.driver_id.user_id, 'fa-reply', text, rec.vehicle_id.name, '/fleet/driver/trip/%d' % rec.shipment_id.id)
        return done


class FleetopsExpenseNotice(models.Model):
    _inherit = 'fleetops.expense'

    def write(self, vals):
        before = {rec.id: rec.state for rec in self.sudo()} if 'state' in vals else {}
        done = super().write(vals)
        words = {'approved': ('fa-check-circle-o', 'Your cost was approved'), 'rejected': ('fa-times-circle-o', 'Your cost was not approved')}
        for rec in self.sudo() if before else ():
            if rec.state != before[rec.id] and rec.state in words:
                self.env['fleetops.notice']._tell(rec.driver_id.user_id, *words[rec.state],
                                                  '%s, %s' % (dict(rec._fields['category']._description_selection(self.env))[rec.category], rec.currency_id.format(rec.amount)), '/fleet/driver/costs')
        return done
