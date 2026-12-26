from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

STAFF = ('owner', 'manager', 'marketing', 'driver')
OFFICE = ('owner', 'manager')
# The rooms every company has, and who is in them. Nobody else can see what is written there.
ROOMS = [('everyone', 'Everyone', STAFF), ('drivers', 'Drivers', ('driver',)), ('managers', 'Managers', OFFICE), ('marketing', 'Marketing', ('marketing',))]
ROOM_ROLES = {key: roles for key, _name, roles in ROOMS}
MAX_TEXT = 2000


class FleetopsChat(models.Model):
    """A conversation inside one company.

    Nobody has direct access to these tables: everything goes through the methods below, and each one
    first checks that the person belongs to the conversation."""
    _name = 'fleetops.chat'
    _description = 'Conversation'
    _order = 'last_at desc, id desc'

    kind = fields.Selection([('room', 'Room for a role'), ('group', 'Group'), ('direct', 'Two people'), ('customer', 'Customer and office')], required=True)
    room = fields.Selection([(key, name) for key, name, _roles in ROOMS])
    name = fields.Char()
    user_ids = fields.Many2many('res.users', 'fleetops_chat_user_rel', 'chat_id', 'user_id')
    customer_id = fields.Many2one('fleetops.customer', ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    line_ids = fields.One2many('fleetops.chat.line', 'chat_id')
    last_line_id = fields.Many2one('fleetops.chat.line', ondelete='set null')
    last_at = fields.Datetime(index=True)

    _one_room = models.Constraint('UNIQUE(company_id, room)', 'A company has each room once.')
    _one_customer = models.Constraint('UNIQUE(customer_id)', 'A customer has one conversation with the office.')

    # ---------------- who belongs to what ----------------
    @api.model
    def _domain_for(self, user):
        """The conversations of this person, and only those."""
        role = user._get_fleetops_role()
        if role == 'customer':
            return [('kind', '=', 'customer'), ('customer_id.user_id', '=', user.id)]
        if role not in STAFF:
            return [('id', '=', 0)]
        rooms = [key for key, _name, roles in ROOMS if role in roles]
        mine = ['|', '&', ('kind', '=', 'room'), ('room', 'in', rooms), '&', ('kind', 'in', ('group', 'direct')), ('user_ids', 'in', user.id)]
        if role in OFFICE:
            mine = ['|', '&', ('kind', '=', 'customer'), ('last_at', '!=', False)] + mine
        return [('company_id', '=', user.company_id.id)] + mine

    @api.model
    def _mine(self, user):
        role = user._get_fleetops_role()
        if role in STAFF:
            self._make_rooms(user.company_id)
        elif role == 'customer':
            customer = self.env['fleetops.customer'].sudo().search([('user_id', '=', user.id)], limit=1)
            if customer:
                self._for_customer(customer)
        return self.sudo().search(self._domain_for(user))

    @api.model
    def _open(self, user, chat_id):
        """One conversation, or nothing when it is not theirs."""
        found = self.sudo().search(self._domain_for(user) + [('id', '=', chat_id)])
        role = user._get_fleetops_role()
        if not found and role in OFFICE:   # the office may start a conversation with a customer
            found = self.sudo().search([('id', '=', chat_id), ('kind', '=', 'customer'), ('company_id', '=', user.company_id.id)])
        return found

    @api.model
    def _make_rooms(self, company):
        there = self.sudo().search([('company_id', '=', company.id), ('kind', '=', 'room')]).mapped('room')
        self.sudo().create([{'kind': 'room', 'room': key, 'name': name, 'company_id': company.id} for key, name, _roles in ROOMS if key not in there])

    @api.model
    def _room(self, company, key):
        self._make_rooms(company)
        return self.sudo().search([('company_id', '=', company.id), ('room', '=', key)], limit=1)

    @api.model
    def _for_customer(self, customer):
        customer = customer.sudo()
        return self.sudo().search([('customer_id', '=', customer.id)], limit=1) or self.sudo().create(
            {'kind': 'customer', 'customer_id': customer.id, 'company_id': customer.company_id.id})

    @api.model
    def _colleagues(self, user):
        """Everybody this person can write to."""
        if user._get_fleetops_role() not in STAFF:
            return self.env['res.users']
        people = self.env['res.users'].sudo().search([('share', '=', False), ('company_id', '=', user.company_id.id), ('id', '!=', user.id)], order='name')
        return people.filtered(lambda u: u._get_fleetops_role() in STAFF)

    @api.model
    def _start(self, user, people, name=''):
        """With one person: the conversation you already have. With more: a new group."""
        people = people & self._colleagues(user)
        if not people:
            raise UserError("Choose at least one person.")
        name = (name or '').strip()[:60]
        if len(people) == 1 and not name:
            for chat in self.sudo().search([('kind', '=', 'direct'), ('company_id', '=', user.company_id.id), ('user_ids', 'in', user.id)]):
                if chat.user_ids == people | user:
                    return chat
            return self.sudo().create({'kind': 'direct', 'company_id': user.company_id.id, 'user_ids': [(6, 0, (people | user).ids)]})
        return self.sudo().create({'kind': 'group', 'company_id': user.company_id.id, 'user_ids': [(6, 0, (people | user).ids)],
                                   'name': name or ', '.join(p.name.split()[0] for p in people[:3]), 'last_at': fields.Datetime.now()})

    def _people(self):
        """The people who can read this conversation."""
        self.ensure_one()
        chat = self.sudo()
        if chat.kind in ('group', 'direct'):
            return chat.user_ids
        staff = self.env['res.users'].sudo().search([('share', '=', False), ('company_id', '=', chat.company_id.id)], order='name')
        roles = ROOM_ROLES[chat.room] if chat.kind == 'room' else OFFICE
        return staff.filtered(lambda u: u._get_fleetops_role() in roles) | chat.customer_id.user_id

    # ---------------- names ----------------
    def _title(self, user):
        self.ensure_one()
        chat = self.sudo()
        if chat.kind == 'direct':
            return (chat.user_ids - user)[:1].name or 'Somebody who left'
        if chat.kind == 'customer':
            return chat.company_id.name if chat.customer_id.user_id == user else chat.customer_id.name
        return chat.name

    def _note(self, user):
        """Under the name: who can read along."""
        self.ensure_one()
        if self.kind == 'room':
            return {'everyone': 'Everybody who works here', 'drivers': 'Only drivers see this', 'managers': 'Only managers and owners see this', 'marketing': 'Only marketing sees this'}[self.room]
        if self.kind == 'group':
            return ', '.join('You' if p == user else p.name for p in self._people())
        if self.kind == 'customer':
            return 'You and the office' if self.customer_id.user_id == user else 'This customer, managers and owners'
        return 'Only the two of you'

    # ---------------- writing and reading ----------------
    def _say(self, user, text, news=None):
        """Add a message. Without `news` the person must belong to the conversation."""
        self.ensure_one()
        text = (text or '').replace('\r\n', '\n').strip()
        if not text:
            raise UserError("Write something first.")
        if len(text) > MAX_TEXT:
            raise UserError("This message is too long. The limit is %d characters." % MAX_TEXT)
        if not news and not self._open(user, self.id):
            raise AccessError("This is not your conversation.")
        line = self.env['fleetops.chat.line'].sudo().create({'chat_id': self.id, 'author_id': user.id, 'body': text, 'news_id': news.id if news else False})
        self.sudo().write({'last_line_id': line.id, 'last_at': fields.Datetime.now()})
        if not news:
            self._seen(user)
        return line

    def _seen(self, user):
        self.ensure_one()
        last = self.sudo().last_line_id.id or 0
        self.env.cr.execute("""
            INSERT INTO fleetops_chat_seen (chat_id, user_id, line_no) VALUES (%s, %s, %s)
            ON CONFLICT (chat_id, user_id) DO UPDATE SET line_no = EXCLUDED.line_no WHERE fleetops_chat_seen.line_no < EXCLUDED.line_no""", (self.id, user.id, last))
        self.env['fleetops.chat.seen'].invalidate_model()

    @api.model
    def _unread(self, user, chats=None):
        """{conversation: number of new messages}. What was written before somebody joined does not count."""
        chats = self.sudo().search(self._domain_for(user) + [('last_line_id', '!=', False)]) if chats is None else chats
        if not chats:
            return {}
        seen = {s.chat_id.id: s.line_no for s in self.env['fleetops.chat.seen'].sudo().search([('user_id', '=', user.id), ('chat_id', 'in', chats.ids)])}
        found = {}
        for chat in chats:
            if chat.last_line_id and chat.last_line_id.id > seen.get(chat.id, 0):
                number = self.env['fleetops.chat.line'].sudo().search_count([
                    ('chat_id', '=', chat.id), ('id', '>', seen.get(chat.id, 0)), ('author_id', '!=', user.id), ('create_date', '>=', user.create_date - timedelta(seconds=5))])
                if number:
                    found[chat.id] = number
        return found


class FleetopsChatLine(models.Model):
    _name = 'fleetops.chat.line'
    _description = 'Message in a Conversation'
    _order = 'id'

    chat_id = fields.Many2one('fleetops.chat', required=True, index=True, ondelete='cascade')
    author_id = fields.Many2one('res.users', ondelete='set null')
    body = fields.Text(required=True)
    news_id = fields.Many2one('fleetops.news', ondelete='set null')


class FleetopsChatSeen(models.Model):
    """How far somebody has read."""
    _name = 'fleetops.chat.seen'
    _description = 'Read Messages'

    chat_id = fields.Many2one('fleetops.chat', required=True, index=True, ondelete='cascade')
    user_id = fields.Many2one('res.users', required=True, index=True, ondelete='cascade')
    line_no = fields.Integer(default=0)

    _once = models.Constraint('UNIQUE(chat_id, user_id)', 'One line per person and conversation.')
