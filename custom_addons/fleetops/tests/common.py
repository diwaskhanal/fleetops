from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase


class FleetopsCommon(TransactionCase):
    """Two separate companies, each with an owner, a manager, a driver and a customer."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.loc_a, cls.loc_b, cls.loc_c = cls.env['fleetops.location'].create([
            {'name': 'Place A', 'company_id': False}, {'name': 'Place B', 'company_id': False}, {'name': 'Place C', 'company_id': False}])
        cls.a = cls._make_company('Alpha')
        cls.b = cls._make_company('Beta')

    @classmethod
    def _make_user(cls, company, login, group):
        user = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': '%s@example.com' % login, 'email': '%s@example.com' % login,
            'password': '%s-password' % login, 'company_id': company.id, 'company_ids': [(6, 0, [company.id])],
            'group_ids': [(6, 0, [cls.env.ref(g).id for g in group])]})
        return user

    @classmethod
    def _make_company(cls, name):
        env, low = cls.env, name.lower()
        company = env['res.company'].create({'name': name})
        data = type('CompanyData', (), {})()
        data.company = company
        staff = 'base.group_user'
        data.owner = cls._make_user(company, low + '_owner', [staff, 'fleetops.group_fleetops_owner'])
        data.manager = cls._make_user(company, low + '_manager', [staff, 'fleetops.group_fleetops_manager'])
        data.driver_user = cls._make_user(company, low + '_driver', [staff, 'fleetops.group_fleetops_driver'])
        data.marketing = cls._make_user(company, low + '_marketing', [staff, 'fleetops.group_fleetops_marketing'])
        data.portal = cls._make_user(company, low + '_customer', ['base.group_portal'])
        data.vehicle = env['fleetops.vehicle'].create({
            'name': name + ' Truck', 'license_plate': name + '-1', 'vehicle_type': 'truck', 'max_weight_capacity': 3000,
            'fuel_efficiency': 8, 'daily_rate': 10000, 'hourly_rate': 1000, 'company_id': company.id})
        data.driver = env['fleetops.driver'].create({
            'name': name + ' Driver', 'license_number': 'DL-' + name, 'user_id': data.driver_user.id,
            'company_id': company.id})
        data.customer = env['fleetops.customer'].create({
            'name': name + ' Customer', 'email': low + '_customer@example.com', 'phone': '9800000000',
            'user_id': data.portal.id, 'company_id': company.id})
        data.shipment = cls._make_shipment(data)
        return data

    @classmethod
    def _make_shipment(cls, data, days_from_now=10, days=2, **extra):
        start = fields.Datetime.now().replace(microsecond=0) + timedelta(days=days_from_now)
        vals = {'company_id': data.company.id, 'customer_id': data.customer.id, 'vehicle_id': data.vehicle.id,
                'driver_id': data.driver.id, 'origin_id': cls.loc_a.id, 'destination_id': cls.loc_b.id,
                'weight': 100, 'distance_km': 80, 'scheduled_start': start,
                'expected_delivery': start + timedelta(days=days)}
        vals.update(extra)
        return cls.env['fleetops.shipment'].create(vals)
