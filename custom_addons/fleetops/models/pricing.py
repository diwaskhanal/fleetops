from odoo import api, fields, models
from odoo.exceptions import ValidationError

VEHICLE_TYPES = [('bike', 'Motorcycle'), ('van', 'Van'), ('truck', 'Truck')]
# Starting values for a new company. Each company changes its own under Fleet > Settings.
DEFAULT_RATES = {
    'bike': {'fuel_efficiency': 35.0, 'daily_rate': 1500.0, 'hourly_rate': 150.0},
    'van': {'fuel_efficiency': 12.0, 'daily_rate': 5000.0, 'hourly_rate': 500.0},
    'truck': {'fuel_efficiency': 8.0, 'daily_rate': 10000.0, 'hourly_rate': 1000.0},
}
DEFAULT_TIERS = [(30, 20.0), (15, 15.0), (7, 10.0), (3, 5.0)]


class FleetopsRate(models.Model):
    _name = 'fleetops.rate'
    _description = 'Quote Rate per Vehicle Type'
    _order = 'id'

    config_id = fields.Many2one('fleetops.proof.config', required=True, ondelete='cascade', index=True)
    vehicle_type = fields.Selection(VEHICLE_TYPES, required=True)
    fuel_efficiency = fields.Float(string='Mileage (km per litre)')
    daily_rate = fields.Float(string='Price per day')
    hourly_rate = fields.Float(string='Price per extra hour')

    _type_unique = models.Constraint('UNIQUE(config_id, vehicle_type)', 'Each vehicle type can only have one rate.')

    @api.constrains('fuel_efficiency', 'daily_rate', 'hourly_rate')
    def _check_positive(self):
        for rec in self:
            if min(rec.fuel_efficiency, rec.daily_rate, rec.hourly_rate) < 0:
                raise ValidationError("Mileage and prices cannot be negative.")


class FleetopsDiscountTier(models.Model):
    _name = 'fleetops.discount.tier'
    _description = 'Long Booking Discount'
    _order = 'min_days desc'

    config_id = fields.Many2one('fleetops.proof.config', required=True, ondelete='cascade', index=True)
    min_days = fields.Integer(string='From (days)', required=True)
    percent = fields.Float(string='Discount (%)', required=True)

    _days_unique = models.Constraint('UNIQUE(config_id, min_days)', 'There is already a discount for this number of days.')

    @api.constrains('min_days', 'percent')
    def _check_values(self):
        for rec in self:
            if rec.min_days < 1 or not 0 <= rec.percent <= 100:
                raise ValidationError("A discount starts from at least 1 day and is between 0 and 100 percent.")


class FleetopsProofConfig(models.Model):
    _inherit = 'fleetops.proof.config'

    currency_id = fields.Many2one(
        'res.currency', string='Currency', domain=[('active', '=', True)],
        default=lambda self: self.env.ref('base.NPR', raise_if_not_found=False) or self.env.company.currency_id)
    fuel_price = fields.Float(string='Fuel price per litre', default=170.0)
    handling_rate = fields.Float(string='Handling charge per kg', default=1.0)
    tax_name = fields.Char(string='Tax name', default='VAT')
    tax_percent = fields.Float(string='Tax (%)', help='Added on top of every price. Leave at 0 if you do not charge tax.')
    rate_ids = fields.One2many('fleetops.rate', 'config_id', string='Rates used for customer quotes')
    tier_ids = fields.One2many('fleetops.discount.tier', 'config_id', string='Long booking discounts')

    _company_unique = models.Constraint('UNIQUE(company_id)', 'This company already has its settings.')

    @api.constrains('fuel_price', 'handling_rate', 'tax_percent')
    def _check_prices(self):
        for rec in self:
            if rec.fuel_price < 0 or rec.handling_rate < 0 or not 0 <= rec.tax_percent <= 100:
                raise ValidationError("Prices cannot be negative and tax must be between 0 and 100 percent.")

    @api.model
    def _for_company(self, company):
        rec = super()._for_company(company)
        if not rec.rate_ids:
            rec.write({
                'rate_ids': [(0, 0, dict(rate, vehicle_type=vt)) for vt, rate in DEFAULT_RATES.items()],
                'tier_ids': [] if rec.tier_ids else [
                    (0, 0, {'min_days': days, 'percent': pct}) for days, pct in DEFAULT_TIERS],
            })
        return rec

    def _rates(self):
        """Quote rates by vehicle type, as plain values."""
        self.ensure_one()
        return {r.vehicle_type: {'fuel_efficiency': r.fuel_efficiency, 'daily_rate': r.daily_rate,
                                 'hourly_rate': r.hourly_rate} for r in self.rate_ids}

    def _tiers(self):
        """[(days, share)] with the longest booking first."""
        self.ensure_one()
        return [(t.min_days, t.percent / 100.0) for t in self.tier_ids.sorted('min_days', reverse=True)]

    def _price_parts(self, rate, weight, distance_km, days, hours):
        """The one place where a price is worked out."""
        self.ensure_one()
        fuel = distance_km / rate['fuel_efficiency'] * self.fuel_price if rate.get('fuel_efficiency') else 0.0
        time_charge = days * rate.get('daily_rate', 0.0) + hours * rate.get('hourly_rate', 0.0)
        discount = next((share for min_days, share in self._tiers() if days >= min_days), 0.0)
        handling = weight * self.handling_rate
        return {'fuel': fuel, 'time': time_charge, 'discount': discount, 'handling': handling,
                'total': fuel + time_charge * (1 - discount) + handling}
