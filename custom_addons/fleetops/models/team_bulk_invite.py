import base64
import csv
import io
import secrets
import string

from odoo import models, fields, api


def _generate_password(length=10):
    alphabet = string.ascii_letters + string.digits
    return ''.join(secrets.choice(alphabet) for _ in range(length))


class FleetopsTeamBulkInviteLine(models.TransientModel):
    _name = 'fleetops.team.bulk.invite.line'
    _description = 'Bulk Invite Result Line'

    wizard_id = fields.Many2one('fleetops.team.bulk.invite', ondelete='cascade')
    name = fields.Char()
    email = fields.Char()
    password = fields.Char()
    fleetops_role = fields.Char(string='Role')
    status = fields.Char()


class FleetopsTeamBulkInvite(models.TransientModel):
    _name = 'fleetops.team.bulk.invite'
    _description = 'Bulk Invite Team Members'

    state = fields.Selection([
        ('upload', 'Upload'),
        ('done', 'Done'),
    ], default='upload')
    csv_file = fields.Binary(string='CSV File')
    csv_filename = fields.Char(string='Filename')
    line_ids = fields.One2many('fleetops.team.bulk.invite.line', 'wizard_id', string='Results')

    VALID_ROLES = ('driver', 'manager', 'owner')

    def action_import(self):
        self.ensure_one()
        if not self.csv_file:
            return

        raw = base64.b64decode(self.csv_file)
        text = raw.decode('utf-8-sig')
        reader = csv.DictReader(io.StringIO(text))

        lines = []
        company = self.env.company
        Users = self.env['res.users'].sudo()

        for row in reader:
            name = (row.get('name') or '').strip()
            email = (row.get('email') or '').strip()
            role = (row.get('role') or 'driver').strip().lower()

            if not name or not email:
                lines.append((0, 0, {
                    'name': name or '(missing)',
                    'email': email or '(missing)',
                    'password': '',
                    'fleetops_role': role,
                    'status': 'Skipped - missing name or email',
                }))
                continue

            if role not in self.VALID_ROLES:
                role = 'driver'

            if Users.search([('login', '=', email)]):
                lines.append((0, 0, {
                    'name': name,
                    'email': email,
                    'password': '',
                    'fleetops_role': role,
                    'status': 'Skipped - already exists',
                }))
                continue

            password = _generate_password()
            user = Users.create({
                'name': name,
                'login': email,
                'email': email,
                'password': password,
                'company_id': company.id,
                'company_ids': [(4, company.id)],
            })
            user.fleetops_role = role

            lines.append((0, 0, {
                'name': name,
                'email': email,
                'password': password,
                'fleetops_role': role,
                'status': 'Created',
            }))

        self.write({'line_ids': lines, 'state': 'done'})
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'fleetops.team.bulk.invite',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }
