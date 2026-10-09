from odoo import api, models


class ResUsersDriverSync(models.Model):
    _inherit = 'res.users'

    def _sync_driver_only(self):
        grp = self.env.ref('fleetops.group_fleetops_driver_only', raise_if_not_found=False)
        drv = self.env.ref('fleetops.group_fleetops_driver', raise_if_not_found=False)
        mgr = self.env.ref('fleetops.group_fleetops_manager', raise_if_not_found=False)
        if not (grp and drv and mgr):
            return
        for user in self.sudo().with_context(skip_driver_sync=True):
            want = drv in user.group_ids and mgr not in user.group_ids and not user.share
            has = grp in user.group_ids
            if want and not has:
                user.write({'group_ids': [(4, grp.id)]})
            elif has and not want:
                user.write({'group_ids': [(3, grp.id)]})

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        if not self.env.context.get('skip_driver_sync'):
            users._sync_driver_only()
        return users

    def write(self, vals):
        res = super().write(vals)
        if 'group_ids' in vals and not self.env.context.get('skip_driver_sync'):
            self._sync_driver_only()
        return res
