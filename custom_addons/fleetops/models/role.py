from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

BASE_GROUP = 'fleetops.group_fleetops_custom'
# What an owner can switch on for a role: key, part of the form, words, what they mean, what it cannot do without.
# Every switch is a group of its own with its own lines in the access table, so a switch that is off is closed
# everywhere and not only hidden on the page. The subscription, prices, payment accounts, the team and the roles stay with owners.
SWITCHES = [
    ('trips', 'Shipments', 'See shipments and bookings', 'With customer, vehicle, driver, prices and payments.', ()),
    ('trips_edit', 'Shipments', 'Plan shipments and approve bookings', 'Add, change, confirm and cancel them.', ('trips',)),
    ('road', 'Shipments', 'Decide about problems on the road', 'Answer drivers, and stop or allow a vehicle after a check.', ('trips',)),
    ('live', 'Shipments', 'See the live map', 'Where the vehicles are now.', ()),
    ('vehicles', 'Vehicles', 'See vehicles', 'With service, checks and documents.', ()),
    ('vehicles_edit', 'Vehicles', 'Change vehicles and plan service', 'Add vehicles, workshop visits, parts and documents.', ('vehicles',)),
    ('people', 'People', 'See drivers and loading crew', 'With phone numbers and results.', ()),
    ('people_edit', 'People', 'Change drivers and loading crew', 'Add, change and remove them.', ('people',)),
    ('customers', 'Customers', 'See customers', 'With reviews and who has gone quiet.', ()),
    ('customers_edit', 'Customers', 'Change and invite customers', 'Add them, correct details, make invitation links.', ('customers',)),
    ('money', 'Money', 'See invoices, payments and costs', '', ('trips',)),
    ('money_edit', 'Money', 'Record payments and approve costs', 'Say yes or no to receipts of drivers.', ('money',)),
    ('reports', 'Company', 'See reports', 'Deliveries and ratings, without amounts.', ()),
    ('news', 'Company', 'Write announcements', 'To customers and to the team.', ()),
    ('tasks', 'Company', 'Use the task board', 'See it, and add and move tasks.', ()),
]
NEEDS = {key: needs for key, _part, _label, _note, needs in SWITCHES}


def group_of(key):
    return 'fleetops.group_can_' + key


class FleetopsRole(models.Model):
    """A role that an owner made for the own company, for example "Engineer"."""
    _name = 'fleetops.role'
    _description = 'Role'
    _order = 'name, id'

    name = fields.Char(string='Name', required=True)
    note = fields.Char(string='What this role is for')
    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company, index=True, ondelete='cascade')
    user_ids = fields.One2many('res.users', 'fleetops_role_id')
    can_trips = fields.Boolean(SWITCHES[0][2], help=SWITCHES[0][3])
    can_trips_edit = fields.Boolean(SWITCHES[1][2], help=SWITCHES[1][3])
    can_road = fields.Boolean(SWITCHES[2][2], help=SWITCHES[2][3])
    can_live = fields.Boolean(SWITCHES[3][2], help=SWITCHES[3][3])
    can_vehicles = fields.Boolean(SWITCHES[4][2], help=SWITCHES[4][3])
    can_vehicles_edit = fields.Boolean(SWITCHES[5][2], help=SWITCHES[5][3])
    can_people = fields.Boolean(SWITCHES[6][2], help=SWITCHES[6][3])
    can_people_edit = fields.Boolean(SWITCHES[7][2], help=SWITCHES[7][3])
    can_customers = fields.Boolean(SWITCHES[8][2], help=SWITCHES[8][3])
    can_customers_edit = fields.Boolean(SWITCHES[9][2], help=SWITCHES[9][3])
    can_money = fields.Boolean(SWITCHES[10][2], help=SWITCHES[10][3])
    can_money_edit = fields.Boolean(SWITCHES[11][2], help=SWITCHES[11][3])
    can_reports = fields.Boolean(SWITCHES[12][2], help=SWITCHES[12][3])
    can_news = fields.Boolean(SWITCHES[13][2], help=SWITCHES[13][3])
    can_tasks = fields.Boolean(SWITCHES[14][2], help=SWITCHES[14][3])

    _one_name = models.Constraint('UNIQUE(company_id, name)', 'You already have a role with this name.')

    @api.constrains('name')
    def _check_name(self):
        taken = {label.lower() for _key, label in self.env['res.users']._fleetops_fixed_roles()} | {'manager', 'owner', 'admin'}
        for role in self:
            if role.name.strip().lower() in taken:
                raise ValidationError("%s is already a role. Choose another name." % role.name.strip())

    def _switched_on(self):
        """What this role can do, with what that needs."""
        self.ensure_one()
        on = {key for key in NEEDS if self['can_' + key]}
        while True:
            more = {need for key in on for need in NEEDS[key]} - on
            if not more:
                return on
            on |= more

    def _groups(self):
        self.ensure_one()
        return self.env['res.groups'].browse([self.env.ref(x).id for x in [BASE_GROUP] + [group_of(k) for k in sorted(self._switched_on())]])

    @api.model_create_multi
    def create(self, vals_list):
        roles = super().create(vals_list)
        roles._complete()
        return roles

    def write(self, vals):
        res = super().write(vals)
        if any(name.startswith('can_') for name in vals):
            self._complete()
            for role in self:
                role.sudo().with_context(active_test=False).user_ids._fleetops_take_role(role)
        return res

    def _complete(self):
        """Changing something without seeing it makes no sense, so the page shows what comes with it."""
        for role in self:
            missing = {'can_' + key: True for key in role._switched_on() if not role['can_' + key]}
            if missing:
                super(FleetopsRole, role).write(missing)

    @api.ondelete(at_uninstall=False)
    def _unlink_unused(self):
        for role in self.sudo().with_context(active_test=False):
            if role.user_ids:
                raise UserError("%s still has this role: %s. Give them another role first." % (role.name, ', '.join(role.user_ids.mapped('name')[:5])))
            if self.env['fleetops.team.invitation'].sudo().search_count([('fleetops_role', '=', 'role_%d' % role.id), ('state', '=', 'pending')]):
                raise UserError("An open invitation still uses this role. Delete the invitation first.")


class ResUsers(models.Model):
    _inherit = 'res.users'

    fleetops_role_id = fields.Many2one('fleetops.role', string='Own role of the company', readonly=True, copy=False, ondelete='restrict', groups='base.group_erp_manager')

    @api.model
    def _fleetops_fixed_roles(self):
        return [('driver', 'Driver'), ('marketing', 'Marketing'), ('manager', 'Fleet Manager'), ('owner', 'Company Owner')]

    @api.model
    def _fleetops_role_choices(self):
        """The roles everybody has, and those the owner made. Other companies' roles are never listed."""
        roles = self.env['fleetops.role'].sudo().search([] if self.env.su else [('company_id', 'in', self.env.companies.ids)])
        return self._fleetops_fixed_roles() + [('role_%d' % r.id, r.name) for r in roles]

    @api.model
    def _fleetops_role_from(self, key):
        """The role record behind a choice like "role_12", or nothing."""
        number = key[5:] if isinstance(key, str) and key.startswith('role_') else ''
        return self.env['fleetops.role'].sudo().browse(int(number) if number.isdigit() else []).exists()

    def _fleetops_kind(self):
        """Like the role, but every role an owner made is "custom"."""
        role = self._get_fleetops_role()
        return 'custom' if role and role.startswith('role_') else role

    def _fleetops_can(self, key):
        """Managers and owners can do all of these; a role made by the owner only what is switched on."""
        self.ensure_one()
        return self.has_group('fleetops.group_fleetops_manager') or self.has_group(group_of(key))

    def _fleetops_take_role(self, role):
        """Give these people exactly the rights of the role. An empty role takes all of them away."""
        ours = [self.env.ref(x).id for x in [BASE_GROUP] + [group_of(k) for k in NEEDS]]
        want = role._groups().ids if role else []
        for user in self.sudo():
            commands = [(3, g) for g in ours if g not in want and g in user.group_ids.ids] + [(4, g) for g in want]
            user.write(dict({'fleetops_role_id': role.id if role else False}, **({'group_ids': commands} if commands else {})))
