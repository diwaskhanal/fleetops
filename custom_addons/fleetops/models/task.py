from odoo import fields, models


class FleetopsTask(models.Model):
    """Something the company wants to get done. A card on the board of the owners."""
    _name = 'fleetops.task'
    _description = 'Task'
    _inherit = ['mail.thread']
    _order = 'important desc, date_due, id desc'

    name = fields.Char(required=True, tracking=True)
    note = fields.Text(string='Details')
    state = fields.Selection([('todo', 'To do'), ('doing', 'In progress'), ('waiting', 'On hold'), ('blocked', 'Blocked'), ('done', 'Done')], default='todo', required=True, tracking=True, index=True)
    area = fields.Selection([('vehicles', 'Vehicles'), ('people', 'People'), ('customers', 'Customers'), ('money', 'Money'), ('other', 'Something else')], default='other', required=True)
    user_id = fields.Many2one('res.users', string='Who does it', tracking=True, ondelete='set null')
    date_due = fields.Date(string='Until', tracking=True)
    important = fields.Boolean()
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
