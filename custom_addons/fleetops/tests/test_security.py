from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import FleetopsCommon

DENIED = UserError  # access and validation errors are kinds of UserError


@tagged('post_install', '-at_install', 'fleetops')
class TestSecurity(FleetopsCommon):

    def _count(self, model, user, domain=()):
        return self.env[model].with_user(user).search_count(list(domain))

    # ---------------- one company never sees another ----------------
    def test_records_of_other_companies_are_hidden(self):
        self.env['fleetops.vehicle.part'].create({'name': 'Beta belt', 'vehicle_id': self.b.vehicle.id})
        for model in ('fleetops.vehicle', 'fleetops.driver', 'fleetops.customer', 'fleetops.shipment'):
            found = self.env[model].with_user(self.a.manager).search([])
            self.assertEqual(found.sudo().company_id, self.a.company, model)
        parts = self.env['fleetops.vehicle.part'].with_user(self.a.manager).search([])
        self.assertNotIn('Beta belt', parts.mapped('name'))

    def test_staff_and_contacts_of_other_companies_are_hidden(self):
        for user in (self.a.owner, self.a.manager, self.a.driver_user):
            self.assertFalse(self._count('res.users', user, [('id', 'in', (
                self.b.owner | self.b.manager | self.b.driver_user | self.b.portal).ids)]), user.name)
            self.assertFalse(self._count('res.partner', user, [('id', 'in', (
                self.b.owner | self.b.manager | self.b.driver_user | self.b.portal).partner_id.ids)]), user.name)

    @mute_logger('odoo.addons.base.models.ir_rule', 'odoo.addons.base.models.ir_model')
    def test_records_cannot_be_linked_across_companies(self):
        with self.assertRaises(DENIED):
            self.a.shipment.with_user(self.a.manager).write({'customer_id': self.b.customer.id})
            self.env.flush_all()

    @mute_logger('odoo.addons.base.models.ir_rule', 'odoo.addons.base.models.ir_model')
    def test_shared_places_cannot_be_changed_by_one_company(self):
        with self.assertRaises(DENIED):
            self.loc_a.with_user(self.a.manager).write({'name': 'Hacked'})
        place = self.env['fleetops.location'].with_user(self.a.manager).create({'name': 'Alpha depot'})
        self.assertFalse(self._count('fleetops.location', self.b.manager, [('id', '=', place.id)]))

    # ---------------- the owner is not the system administrator ----------------
    @mute_logger('odoo.addons.base.models.ir_rule', 'odoo.addons.base.models.ir_model')
    def test_owner_cannot_touch_the_system_administrator(self):
        admin = self.env.ref('base.user_admin')
        with self.assertRaises(DENIED):
            admin.with_user(self.a.owner).write({'password': 'taken-over'})

    @mute_logger('odoo.addons.base.models.ir_rule', 'odoo.addons.base.models.ir_model')
    def test_owner_cannot_become_system_administrator(self):
        with self.assertRaises(DENIED):
            self.a.owner.with_user(self.a.owner).write({'group_ids': [(4, self.env.ref('base.group_system').id)]})

    @mute_logger('odoo.addons.base.models.ir_rule', 'odoo.addons.base.models.ir_model')
    def test_owner_cannot_join_another_company(self):
        with self.assertRaises(DENIED):
            self.a.owner.with_user(self.a.owner).write({'company_ids': [(4, self.b.company.id)]})

    @mute_logger('odoo.addons.base.models.ir_rule', 'odoo.addons.base.models.ir_model')
    def test_owner_cannot_set_a_team_members_password(self):
        with self.assertRaises(DENIED):
            self.a.manager.with_user(self.a.owner).write({'password': 'new-password'})

    def test_owner_can_change_roles_and_deactivate(self):
        manager = self.a.manager.with_user(self.a.owner)
        manager.write({'fleetops_role': 'driver'})
        self.assertEqual(self.a.manager._get_fleetops_role(), 'driver')
        manager.write({'active': False})
        self.assertFalse(self.a.manager.active)

    @mute_logger('odoo.addons.base.models.ir_rule', 'odoo.addons.base.models.ir_model')
    def test_last_owner_cannot_be_removed(self):
        with self.assertRaises(DENIED):
            self.a.owner.with_user(self.a.owner).write({'fleetops_role': 'manager'})

    @mute_logger('odoo.addons.base.models.ir_rule', 'odoo.addons.base.models.ir_model')
    def test_only_the_owner_changes_the_tracker_key(self):
        cfg = self.env['fleetops.proof.config']._for_company(self.a.company)
        old = cfg.sudo().tracker_token
        with self.assertRaises(DENIED):
            cfg.with_user(self.a.manager).action_new_tracker_token()
        cfg.with_user(self.a.owner).action_new_tracker_token()
        self.assertNotEqual(cfg.sudo().tracker_token, old)

    # ---------------- drivers see only their own work ----------------
    def test_driver_sees_only_own_trips(self):
        other_user = self._make_user(self.a.company, 'alpha_driver2', ['base.group_user', 'fleetops.group_fleetops_driver'])
        self.env['fleetops.driver'].create({'name': 'Second', 'license_number': 'DL-2', 'user_id': other_user.id,
                                            'company_id': self.a.company.id})
        self.a.shipment.sudo().write({'status': 'confirmed'})
        self.env['fleetops.inspection'].create({
            'shipment_id': self.a.shipment.id, 'vehicle_id': self.a.vehicle.id, 'driver_id': self.a.driver.id,
            'company_id': self.a.company.id})
        for model in ('fleetops.shipment', 'fleetops.stop', 'fleetops.inspection'):
            self.assertTrue(self._count(model, self.a.driver_user), model)
            self.assertFalse(self._count(model, other_user), model)

    @mute_logger('odoo.addons.base.models.ir_rule', 'odoo.addons.base.models.ir_model')
    def test_driver_cannot_read_company_settings_and_keys(self):
        cfg = self.env['fleetops.proof.config']._for_company(self.a.company)
        with self.assertRaises(AccessError):
            cfg.with_user(self.a.driver_user).read(['tracker_token', 'twilio_token'])

    @mute_logger('odoo.addons.base.models.ir_rule', 'odoo.addons.base.models.ir_model')
    def test_driver_cannot_skip_the_inspection(self):
        self.a.shipment.sudo().write({'status': 'confirmed'})
        with self.assertRaises(DENIED):
            self.a.shipment.with_user(self.a.driver_user).write({'status': 'in_transit'})

    # ---------------- customers have no back-office access ----------------
    @mute_logger('odoo.addons.base.models.ir_rule', 'odoo.addons.base.models.ir_model')
    def test_customer_has_no_direct_data_access(self):
        for model in ('fleetops.shipment', 'fleetops.customer', 'fleetops.vehicle', 'fleetops.driver',
                      'fleetops.payment', 'fleetops.proof.config', 'fleetops.location'):
            with self.assertRaises(AccessError):
                self.env[model].with_user(self.a.portal).search([]).mapped('display_name')

    # ---------------- money records stay honest ----------------
    @mute_logger('odoo.addons.base.models.ir_rule', 'odoo.addons.base.models.ir_model')
    def test_recorded_payment_cannot_be_altered(self):
        payment = self.env['fleetops.payment'].with_user(self.a.manager).create(
            {'shipment_id': self.a.shipment.id, 'amount': 500})
        with self.assertRaises(DENIED):
            payment.write({'amount': 5})
        with self.assertRaises(DENIED):
            payment.unlink()

    # ---------------- bookings ----------------
    @mute_logger('odoo.sql_db')
    def test_vehicle_cannot_be_double_booked_by_any_route(self):
        self.a.shipment.with_user(self.a.manager).write({'status': 'confirmed'})
        driver = self.env['fleetops.driver'].create({'name': 'Spare', 'license_number': 'S', 'company_id': self.a.company.id})
        with self.assertRaises(DENIED):
            self._make_shipment(self.a, days_from_now=11, driver_id=driver.id)
        second = self._make_shipment(self.a, days_from_now=30, driver_id=driver.id)
        times = {'scheduled_start': self.a.shipment.scheduled_start, 'expected_delivery': self.a.shipment.expected_delivery}
        for extra in ({}, {'status': 'confirmed'}):
            with self.assertRaises(DENIED):
                second.with_user(self.a.manager).write(dict(times, **extra))

    def test_driver_can_hold_two_bookings_at_different_times(self):
        self.a.shipment.with_user(self.a.manager).action_confirm()
        later = self._make_shipment(self.a, days_from_now=30)
        later.with_user(self.a.manager).action_confirm()
        self.assertEqual(later.status, 'confirmed')
