from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError


class FleetopsPaymentSetup(models.TransientModel):
    """Lets a company owner connect the company's own payment account.

    Payment providers are a system setting in Odoo, so an owner cannot open them. This window
    only ever touches the provider of the owner's company, and never shows a saved key again."""
    _name = 'fleetops.payment.setup'
    _description = 'Connect Online Payments'

    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company)
    code = fields.Selection(selection='_providers', string='Payment provider', required=True)
    mode = fields.Selection([('test', 'Test (no real money)'), ('enabled', 'Live'), ('disabled', 'Switched off')],
                            default='test', required=True)
    when = fields.Selection([('delivered', 'After delivery'), ('confirmed', 'As soon as the trip is confirmed')],
                            string='Customers can pay', default='delivered', required=True)
    line_ids = fields.One2many('fleetops.payment.setup.line', 'setup_id', string='Keys')

    @api.model
    def _providers(self):
        """Only providers that the platform has installed."""
        found = self.env['payment.provider'].sudo().search([('code', '!=', 'none')])
        return sorted({(p.code, dict(p._fields['code']._description_selection(self.env)).get(p.code, p.code)) for p in found})

    @api.model
    def _key_fields(self, code):
        """The key fields of this provider, for example stripe_secret_key."""
        fields_ = self.env['payment.provider']._fields
        return [name for name, f in fields_.items()
                if f.type == 'char' and f.store and (getattr(f, 'required_if_provider', None) == code or name.startswith(code + '_'))]

    def _provider(self, code):
        return self.env['payment.provider'].sudo().search(
            [('code', '=', code), ('company_id', '=', self.company_id.id)], limit=1)

    def _check_owner(self):
        for rec in self:
            if not self.env.user.has_group('fleetops.group_fleetops_owner') or rec.company_id not in self.env.user.company_ids:
                raise AccessError("Only the company owner can connect online payments.")

    @api.onchange('code')
    def _onchange_code(self):
        self.line_ids = [(5, 0, 0)]
        if not self.code:
            return
        self._check_owner()
        provider = self._provider(self.code)
        self.mode = provider.state if provider and provider.state != 'disabled' else 'test'
        labels = self.env['payment.provider']._fields
        self.line_ids = [(0, 0, {'field_name': name, 'label': labels[name].string,
                                 'saved': bool(provider and provider[name])}) for name in self._key_fields(self.code)]

    def action_save(self):
        self.ensure_one()
        self._check_owner()
        self.company_id._fleet_require_feature('online_payments')
        allowed = set(self._key_fields(self.code))
        values = {line.field_name: line.value.strip() for line in self.line_ids
                  if line.field_name in allowed and (line.value or '').strip()}
        provider = self._provider(self.code)
        if not provider:
            template = self.env['payment.provider'].sudo().search([('code', '=', self.code)], order='id', limit=1)
            if not template:
                raise UserError("This provider is not available.")
            provider = template.copy({'company_id': self.company_id.id, 'name': template.name, 'state': 'disabled'})
        needed = [n for n in allowed if getattr(provider._fields[n], 'required_if_provider', None) == self.code]
        if self.mode != 'disabled' and any(not (values.get(n) or provider[n]) for n in needed):
            raise UserError("Please fill in all the keys of the payment provider.")
        provider.write(dict(values, state=self.mode, is_published=self.mode != 'disabled'))
        self.line_ids.write({'value': False})   # do not leave keys behind in this window
        others = self.env['payment.provider'].sudo().search_count(
            [('company_id', '=', self.company_id.id), ('state', '!=', 'disabled'), ('id', '!=', provider.id)])
        config = self.env['fleetops.proof.config']._for_company(self.company_id)
        config.sudo().online_payment = 'off' if self.mode == 'disabled' and not others else self.when
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'type': 'success', 'message': 'Online payments: %s.' % dict(self._fields['mode'].selection)[self.mode],
                           'next': {'type': 'ir.actions.act_window_close'}}}


class FleetopsPaymentSetupLine(models.TransientModel):
    _name = 'fleetops.payment.setup.line'
    _description = 'Payment Provider Key'

    setup_id = fields.Many2one('fleetops.payment.setup', required=True, ondelete='cascade')
    field_name = fields.Char(readonly=True)
    label = fields.Char(string='Key', readonly=True)
    saved = fields.Boolean(string='Saved before', readonly=True)
    value = fields.Char(string='New value')
