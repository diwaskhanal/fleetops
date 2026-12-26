import base64
import csv
import io

from odoo import fields, models
from odoo.exceptions import UserError


class FleetopsTeamBulkInviteLine(models.TransientModel):
    _name = 'fleetops.team.bulk.invite.line'
    _description = 'Bulk Invite Result Line'

    wizard_id = fields.Many2one('fleetops.team.bulk.invite', ondelete='cascade')
    name = fields.Char()
    email = fields.Char()
    link = fields.Char(string='Invitation link')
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

    VALID_ROLES = ('driver', 'marketing', 'manager', 'owner')

    def action_import(self):
        self.ensure_one()
        if not self.csv_file:
            return

        try:
            text = base64.b64decode(self.csv_file).decode('utf-8-sig')
        except UnicodeDecodeError:
            raise UserError("This file is not a CSV text file. Save it as CSV (UTF-8) and try again.")
        reader = csv.DictReader(io.StringIO(text))

        lines = []
        company = self.env.company
        Users = self.env['res.users'].sudo()
        Invitation = self.env['fleetops.team.invitation']

        own = {r.name.lower(): 'role_%d' % r.id for r in self.env['fleetops.role'].search([('company_id', '=', company.id)])}
        for row in reader:
            name = (row.get('name') or '').strip()
            email = (row.get('email') or '').strip()
            role = (row.get('role') or 'driver').strip().lower()

            if not name or not email:
                lines.append((0, 0, {
                    'name': name or '(missing)',
                    'email': email or '(missing)',
                    'fleetops_role': role,
                    'status': 'Skipped - missing name or email',
                }))
                continue

            role = own.get(role, role)
            if role not in self.VALID_ROLES and role not in own.values():
                role = 'driver'

            if Users.with_context(active_test=False).search([('login', '=', email)]):
                lines.append((0, 0, {
                    'name': name,
                    'email': email,
                    'fleetops_role': role,
                    'status': 'Skipped - already exists',
                }))
                continue

            invitation = Invitation.search([('email', '=', email), ('state', '=', 'pending'), ('company_id', '=', company.id)], limit=1)
            if invitation:
                invitation.write({'name': name, 'fleetops_role': role, 'expires_at': fields.Datetime.add(fields.Datetime.now(), days=7)})
            else:
                invitation = Invitation.create({'name': name, 'email': email, 'fleetops_role': role, 'company_id': company.id})

            lines.append((0, 0, {
                'name': name,
                'email': email,
                'link': invitation.link,
                'fleetops_role': role,
                'status': 'Invited',
            }))

        self.write({'line_ids': lines, 'state': 'done'})
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'fleetops.team.bulk.invite',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }
