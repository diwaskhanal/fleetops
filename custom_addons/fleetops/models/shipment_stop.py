from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

MAX_STOPS = 10
LOCKED_SHIPMENT = ('in_transit', 'delivered', 'cancelled')


class FleetopsStopMixin(models.AbstractModel):
    _name = 'fleetops.stop.mixin'
    _description = 'Multi-stop route helpers'

    def _validate_stops(self):
        for rec in self:
            stops = rec.stop_ids.sorted(lambda s: (s.sequence, s.id))
            if not stops:
                continue
            if len(stops) > MAX_STOPS:
                raise ValidationError("A route can have at most %d stops." % MAX_STOPS)
            if len(stops) < 2:
                raise ValidationError("Add at least one pickup and one drop-off.")
            if stops[0].kind != 'pickup':
                raise ValidationError("The first stop must be a pickup.")
            if stops[-1].kind != 'dropoff':
                raise ValidationError("The last stop must be a drop-off.")
            running = 0.0
            for i, s in enumerate(stops):
                label = "Stop %d (%s)" % (i + 1, s.location_id.name)
                if s.weight <= 0:
                    raise ValidationError("%s: weight must be greater than 0 kg." % label)
                if s.boxes < 0 or s.leg_km < 0:
                    raise ValidationError("%s: boxes and distance cannot be negative." % label)
                if i > 0 and s.location_id == stops[i - 1].location_id:
                    raise ValidationError("%s is the same location as the previous stop." % label)
                running += s.weight if s.kind == 'pickup' else -s.weight
                if running < -0.01:
                    raise ValidationError("%s drops off more than the vehicle is carrying at that point." % label)
            if abs(running) > 0.01:
                raise ValidationError(
                    "Total picked up and total dropped off must be equal (difference: %.2f kg)." % abs(running))
            pickups = stops.filtered(lambda s: s.kind == 'pickup')
            pos = {s.id: i for i, s in enumerate(stops)}
            sums = {p.id: [0.0, 0] for p in pickups}
            for i, s in enumerate(stops):
                if s.kind != 'dropoff':
                    continue
                label = "Stop %d (%s)" % (i + 1, s.location_id.name)
                pk = s.pickup_id or (pickups[0] if len(pickups) == 1 else False)
                if not pk or pk.id not in pos:
                    raise ValidationError("%s: choose which pickup this cargo comes from ('Cargo from stop no.')." % label)
                if pos[pk.id] >= i:
                    raise ValidationError("%s: its cargo must be picked up earlier in the route." % label)
                sums[pk.id][0] += s.weight
                sums[pk.id][1] += s.boxes
            for pk in pickups:
                w, b = sums[pk.id]
                if abs(w - pk.weight) > 0.01:
                    raise ValidationError("Pickup at %s carries %.2f kg, but the drop-offs linked to it add up to %.2f kg." % (
                        pk.location_id.name, pk.weight, w))
                if b and pk.boxes and b != pk.boxes:
                    raise ValidationError("Pickup at %s has %d box(es), but its drop-offs add up to %d." % (
                        pk.location_id.name, pk.boxes, b))

    def _sync_from_stops(self):
        for rec in self.sudo():
            stops = rec.stop_ids.sorted(lambda s: (s.sequence, s.id))
            if not stops:
                continue
            pickups = stops.filtered(lambda s: s.kind == 'pickup')
            new = {
                'origin_id': stops[0].location_id.id,
                'destination_id': stops[-1].location_id.id,
                'weight': sum(pickups.mapped('weight')),
                'distance_km': sum(stops[1:].mapped('leg_km')),
            }
            cur = {'origin_id': rec.origin_id.id, 'destination_id': rec.destination_id.id,
                   'weight': rec.weight, 'distance_km': rec.distance_km}
            diff = {k: v for k, v in new.items() if cur[k] != v}
            if diff:
                rec.write(diff)

    @api.onchange('stop_ids')
    def _onchange_stop_ids(self):
        for rec in self:
            stops = rec.stop_ids.sorted(key=lambda s: s.sequence)
            if not stops:
                continue
            pickups = stops.filtered(lambda s: s.kind == 'pickup')
            rec.origin_id = stops[0].location_id
            rec.destination_id = stops[-1].location_id
            rec.weight = sum(pickups.mapped('weight'))
            rec.distance_km = sum(stops[1:].mapped('leg_km'))


class FleetopsStop(models.Model):
    _name = 'fleetops.stop'
    _description = 'Pickup / Drop-off Stop'
    _order = 'sequence, id'
    _check_company_auto = True

    shipment_id = fields.Many2one('fleetops.shipment', ondelete='cascade', index=True)
    request_id = fields.Many2one('fleetops.shipment.request', ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', compute='_compute_company', store=True)
    sequence = fields.Integer(default=10)
    kind = fields.Selection([('pickup', 'Pickup'), ('dropoff', 'Drop-off')], required=True, default='pickup')
    location_id = fields.Many2one('fleetops.location', string='Location', required=True, check_company=True)
    weight = fields.Float(string='Weight (kg)')
    boxes = fields.Integer(string='Boxes')
    leg_km = fields.Float(string='Distance from previous stop (km)')
    note = fields.Char(string='Note')

    pickup_id = fields.Many2one('fleetops.stop', string='Cargo from pickup', ondelete='set null', copy=False)
    from_no = fields.Integer(string='Cargo from stop no.', copy=False,
                             help='For a drop-off: the position (1 = first row) of the pickup its cargo comes from.')

    state = fields.Selection([
        ('pending', 'Upcoming'),
        ('arrived', 'Driver arrived'),
        ('done', 'Done'),
        ('failed_wait', 'Needs manager decision'),
        ('skipped', 'Skipped'),
        ('returned', 'Cargo returned'),
    ], default='pending', index=True, copy=False)
    arrived_at = fields.Datetime(copy=False)
    done_at = fields.Datetime(copy=False)
    recipient_name = fields.Char(copy=False)
    recipient_phone = fields.Char(copy=False)
    barcode = fields.Char(copy=False)
    signature = fields.Binary(attachment=True, copy=False)
    photo = fields.Binary(attachment=True, copy=False)
    proof_note = fields.Char(copy=False)
    fail_reason = fields.Selection([
        ('customer_absent', 'Customer not there'),
        ('wrong_address', 'Wrong or unclear address'),
        ('refused', 'Customer refused the cargo'),
        ('no_access', 'Cannot reach the location'),
        ('other', 'Other'),
    ], copy=False)
    fail_suggestion = fields.Selection([
        ('wait', 'Wait here for a while'),
        ('retry_later', 'Come back to it later in this trip'),
        ('skip', 'Skip it and continue'),
        ('return', 'Return the cargo'),
    ], copy=False)
    fail_note = fields.Char(copy=False)
    fail_at = fields.Datetime(copy=False)
    decision_note = fields.Char(string='Manager note to the driver', copy=False)
    decided_by = fields.Many2one('res.users', readonly=True, copy=False)
    decided_at = fields.Datetime(readonly=True, copy=False)
    is_next = fields.Boolean(compute='_compute_is_next')

    @api.depends('kind', 'location_id', 'shipment_id')
    def _compute_display_name(self):
        kinds = dict(self._fields['kind'].selection)
        for rec in self:
            rec.display_name = '%s: %s (%s)' % (kinds.get(rec.kind, ''), rec.location_id.name or '', rec.shipment_id.name or '')

    @api.depends('state', 'sequence', 'shipment_id.stop_ids.state')
    def _compute_is_next(self):
        for rec in self:
            active = rec.shipment_id.stop_ids.filtered(
                lambda s: s.state in ('pending', 'arrived', 'failed_wait')).sorted(lambda s: (s.sequence, s.id))
            rec.is_next = bool(active) and active[0] == rec

    @api.depends('shipment_id.company_id', 'request_id.company_id')
    def _compute_company(self):
        for rec in self:
            rec.company_id = rec.shipment_id.company_id or rec.request_id.company_id

    def _check_parents_editable(self):
        if self.env.su:
            return
        for rec in self:
            if rec.shipment_id and rec.shipment_id.status in LOCKED_SHIPMENT:
                raise UserError("Stops cannot be changed once the shipment is %s." % rec.shipment_id.status.replace('_', ' '))
            if rec.request_id and rec.request_id.status != 'submitted':
                raise UserError("Stops cannot be changed after the request is %s." % rec.request_id.status)

    def _clear_route_line(self):
        for parent in (self.sudo().shipment_id, self.sudo().request_id):
            parent.filtered('route_line').write({'route_line': False})

    def _sync_parents(self):
        self.mapped('shipment_id')._sync_from_stops()
        self.mapped('request_id')._sync_from_stops()

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                if vals.get('shipment_id'):
                    sh = self.env['fleetops.shipment'].browse(vals['shipment_id'])
                    if sh.status in LOCKED_SHIPMENT:
                        raise UserError("Stops cannot be added once the shipment is %s." % sh.status.replace('_', ' '))
                if vals.get('request_id'):
                    rq = self.env['fleetops.shipment.request'].browse(vals['request_id'])
                    if rq.status != 'submitted':
                        raise UserError("Stops cannot be added after the request is %s." % rq.status)
        recs = super().create(vals_list)
        recs._resolve_links()
        recs._sync_parents()
        return recs

    def write(self, vals):
        self._check_parents_editable()
        res = super().write(vals)
        if {'location_id', 'sequence'} & set(vals):
            self._clear_route_line()
        if 'from_no' in vals and not self.env.context.get('skip_link'):
            self._resolve_links()
        self._sync_parents()
        return res

    def unlink(self):
        self._check_parents_editable()
        shipments, requests = self.mapped('shipment_id'), self.mapped('request_id')
        res = super().unlink()
        shipments._sync_from_stops()
        requests._sync_from_stops()
        return res


    # ---------------- delivery execution (driver + manager) ----------------
    def _manager_users(self):
        self.ensure_one()
        return self.shipment_id.sudo().company_id._fleet_managers()

    def _alert_failed(self):
        from odoo.tools import html_escape
        self.ensure_one()
        ship = self.shipment_id.sudo()
        reasons = dict(self._fields['fail_reason'].selection)
        suggestions = dict(self._fields['fail_suggestion'].selection)
        title = 'URGENT - Delivery problem: %s' % ship.name
        msg = '%s (%s). Reason: %s. Driver suggests: %s.%s Open Fleet > Delivery issues to decide.' % (
            self.display_name, ship.driver_id.name or 'driver', reasons.get(self.fail_reason, ''),
            suggestions.get(self.fail_suggestion, ''), (' Note: %s.' % self.fail_note) if self.fail_note else '')
        for user in self._manager_users():
            ship.activity_schedule('mail.mail_activity_data_todo', date_deadline=fields.Date.context_today(self),
                                   summary='Delivery problem [#%d]' % self.id, note=html_escape(msg), user_id=user.id)
            try:
                self.env['bus.bus']._sendone(user.partner_id, 'simple_notification',
                                             {'title': title, 'message': msg, 'sticky': True, 'type': 'danger'})
            except Exception:
                pass
        ship.message_post(body=html_escape(title + ' - ' + msg))

    def _close_problem_todos(self, feedback):
        for rec in self:
            acts = rec.shipment_id.sudo().activity_ids.filtered(
                lambda a: (a.summary or '') == 'Delivery problem [#%d]' % rec.id)
            if acts:
                acts.action_feedback(feedback=feedback)

    def _decide(self, decision):
        from odoo.tools import html_escape
        self.ensure_one()
        if self.state != 'failed_wait':
            raise UserError("This stop is not waiting for a decision.")
        vals = {'decided_by': self.env.user.id, 'decided_at': fields.Datetime.now()}
        labels = {
            'skip': 'Skip this stop and continue',
            'return': 'Return the cargo',
            'wait': 'Wait at the stop',
            'retry': 'Come back to this stop later',
        }
        if decision == 'skip':
            vals['state'] = 'skipped'
        elif decision == 'return':
            vals['state'] = 'returned'
        elif decision == 'wait':
            vals['state'] = 'arrived'
        else:
            top = max(self.shipment_id.stop_ids.mapped('sequence') or [0])
            vals.update({'state': 'pending', 'sequence': top + 10})
        self.sudo().write(vals)
        if decision == 'retry':
            linked = self.shipment_id.stop_ids.filtered(
                lambda s: s.pickup_id == self and s.state in ('pending', 'arrived')).sorted(lambda s: (s.sequence, s.id))
            for n, d in enumerate(linked, start=1):
                d.sudo().write({'sequence': self.sequence + 10 * n})
        ship = self.shipment_id.sudo()
        ship.message_post(body='Manager %s decided for %s: %s.%s' % (
            html_escape(self.env.user.name), html_escape(self.display_name), labels[decision],
            (' ' + html_escape(self.decision_note)) if self.decision_note else ''))
        self._close_problem_todos('Decided: %s' % labels[decision])
        self.sudo()._after_change()

    def action_decide_skip(self):
        self._decide('skip')

    def action_decide_return(self):
        self._decide('return')

    def action_decide_wait(self):
        self._decide('wait')

    def action_decide_retry(self):
        self._decide('retry')

    def _after_change(self):
        from odoo.tools import html_escape
        for ship in self.mapped('shipment_id').sudo():
            if ship.status != 'in_transit':
                continue
            orphans = ship.stop_ids.filtered(lambda s: s.kind == 'dropoff' and s.state in ('pending', 'arrived')
                                             and s.pickup_id and s.pickup_id.state in ('skipped', 'returned'))
            for d in orphans:
                d.write({'state': 'skipped',
                         'decision_note': 'Nothing to deliver: the cargo for this drop-off was never loaded.'})
                ship.message_post(body='Drop-off at %s was closed automatically because its pickup at %s did not happen.' % (
                    html_escape(d.location_id.name), html_escape(d.pickup_id.location_id.name)))
            if ship.stop_ids.filtered(lambda s: s.state in ('pending', 'arrived', 'failed_wait')):
                continue
            delivered = ship.stop_ids.filtered(lambda s: s.kind == 'dropoff' and s.state == 'done').sorted(
                lambda s: (s.done_at or fields.Datetime.now(), s.id))
            closed = ship.stop_ids.filtered(lambda s: s.state in ('skipped', 'returned'))
            note = ''
            if closed:
                note = ' Not completed: %s.' % ', '.join(closed.mapped('display_name'))
            if delivered:
                vals = {'status': 'delivered'}
                last = delivered[-1]
                if last.recipient_name:
                    vals['pod_received_by'] = last.recipient_name
                if last.photo:
                    vals.update({'pod_photo': last.photo, 'pod_photo_filename': 'delivery-proof.jpg'})
                ship.write(vals)
                ship.message_post(body='All stops are closed. The shipment is marked as delivered.' + html_escape(note))
            else:
                ship.message_post(body='All stops were closed but nothing was delivered. A manager needs to close this '
                                       'shipment.' + html_escape(note))
                for user in self[:1]._manager_users():
                    ship.activity_schedule('mail.mail_activity_data_todo', date_deadline=fields.Date.context_today(self),
                                           summary='No delivery completed: %s' % ship.name,
                                           note='Every stop was skipped or returned. Please review and close the shipment.',
                                           user_id=user.id)

    def _resolve_links(self):
        for rec in self.sudo():
            if not rec.from_no:
                continue
            parent = rec.shipment_id or rec.request_id
            siblings = parent.stop_ids.sorted(lambda s: (s.sequence, s.id))
            idx = rec.from_no - 1
            target = siblings[idx] if 0 <= idx < len(siblings) else None
            vals = {'from_no': 0}
            if target and target.kind == 'pickup' and target != rec:
                vals['pickup_id'] = target.id
            rec.with_context(skip_link=True).write(vals)
