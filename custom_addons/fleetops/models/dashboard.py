from datetime import timedelta

import pytz
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models


class FleetopsDashboard(models.AbstractModel):
    """All numbers of the start screen in one call, added up by the database."""
    _name = 'fleetops.dashboard'
    _description = 'Dashboard Numbers'

    @api.model
    def get_data(self):
        env = self.env
        if not env.user.has_group('fleetops.group_fleetops_manager'):
            return {'manager': False}
        Shipment = env['fleetops.shipment']
        today = fields.Date.context_today(self)
        company = env.company
        currency = env['fleetops.proof.config']._for_company(company).currency_id
        mine = [('company_id', '=', company.id)]
        month = today.replace(day=1)
        delivered = mine + [('status', '=', 'delivered')]

        by_status = dict(Shipment._read_group(mine, ['status'], ['__count']))
        months = []
        for back in range(5, -1, -1):
            start = month - relativedelta(months=back)
            begin, end = self._utc(start), self._utc(start + relativedelta(months=1))
            income, count = Shipment._read_group(
                delivered + [('pod_delivered_at', '>=', begin), ('pod_delivered_at', '<', end)], [], ['final_cost:sum', '__count'])[0]
            months.append({'key': str(start), 'label': start.strftime('%b'), 'value': income or 0.0, 'count': count})
        busiest = Shipment._read_group(
            mine + [('status', '!=', 'cancelled')], ['vehicle_id'], ['__count'], order='__count desc', limit=5)
        owed = Shipment._read_group(delivered + [('balance', '>', 0.005)], [], ['balance:sum', '__count'])[0]
        soon = today + timedelta(days=30)
        documents = env['fleetops.document'].search(mine + [('expiry_date', '!=', False), ('expiry_date', '<=', soon)], limit=8)
        costs = env['fleetops.expense']._read_group(mine + [('state', '=', 'submitted')], [], ['amount:sum', '__count'])[0]
        return {
            'manager': True, 'company': company.name, 'currency_id': currency.id,
            'total': sum(by_status.values()), 'by_status': by_status,
            'in_transit': by_status.get('in_transit', 0), 'delivered_month': months[-1]['count'], 'income_month': months[-1]['value'],
            'owed': owed[0] or 0.0, 'owed_count': owed[1], 'months': months,
            'busiest': [{'id': v.id, 'label': v.name, 'value': n} for v, n in busiest if v],
            'requests': env['fleetops.shipment.request'].search_count(mine + [('status', '=', 'submitted')]),
            'documents': [{'id': d.id, 'name': d.name, 'days': d.days_left} for d in documents],
            'costs_to_check': costs[1], 'costs_amount': costs[0] or 0.0,
            'subscription': self._subscription(company, today),
            'steps': self._first_steps(company),
        }

    def _utc(self, day):
        """Start of a day in the time zone of the user, as stored in the database."""
        zone = pytz.timezone(self.env.user.tz or 'UTC')
        start = zone.localize(fields.Datetime.to_datetime(day))
        return start.astimezone(pytz.utc).replace(tzinfo=None)

    def _subscription(self, company, today):
        """A line for the owner when something needs to be done, otherwise nothing."""
        sub = company._fleet_subscription()
        if not sub or not self.env.user.has_group('fleetops.group_fleetops_owner'):
            return False
        left = (sub.date_end - today).days
        if sub.state == 'trial':
            return {'level': 'info', 'text': 'Days left of the free trial: %d.' % max(0, left)}
        if sub.state == 'past_due':
            return {'level': 'warning', 'text': 'Your subscription payment is due.'}
        if sub.state in ('suspended', 'cancelled'):
            return {'level': 'danger', 'text': 'Your subscription is paused. Nothing new can be added until it is started again.'}
        return False

    def _first_steps(self, company):
        """A short list for a new company. Disappears when everything is done."""
        mine = [('company_id', '=', company.id)]
        steps = [
            ('Add a vehicle', 'fleetops.vehicle', 'fleetops.action_fleetops_hub_vehicles'),
            ('Add a driver', 'fleetops.driver', 'fleetops.action_fleetops_hub_vehicles'),
            ('Add a customer', 'fleetops.customer', 'fleetops.action_fleetops_hub_customers'),
            ('Plan your first shipment', 'fleetops.shipment', 'fleetops.action_fleetops_shipment'),
        ]
        rows = [{'label': label, 'done': bool(self.env[model].search_count(mine, limit=1)), 'action': action}
                for label, model, action in steps]
        return [] if all(r['done'] for r in rows) else rows
