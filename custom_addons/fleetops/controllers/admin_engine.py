"""Turns a short description of a screen (see admin_sections.py) into website pages.

Everything here runs with the rights of the signed-in person, never as the system. So the access
table, the record rules and the checks in the models decide what somebody can see or change;
these pages only leave out what would not work anyway."""
import base64
import csv
import io
import logging
import re
from datetime import datetime

import psycopg2
import pytz

from werkzeug.exceptions import NotFound

from odoo import fields
from odoo.exceptions import AccessError, MissingError, UserError, ValidationError
from odoo.http import request
from odoo.tools import format_date, format_datetime

_logger = logging.getLogger(__name__)

PAGE = 40
MAX_FILE = 10 * 1024 * 1024
MAX_ROWS = 60
FILE_TYPES = ((b'\xff\xd8\xff', '.jpg'), (b'\x89PNG\r\n\x1a\n', '.png'), (b'%PDF-', '.pdf'))
PHONE = re.compile(r'^[+-][\d .,()-]*$')
NUMBERS = ('integer', 'float', 'monetary')


class Act:
    """A button on a record. `run(rec, answers)` may return a text, an address, or an Odoo action."""

    def __init__(self, key, label, run, when=None, style='outline-secondary', confirm=None, ask=None, role=None, switch=None):
        self.key, self.label, self.run, self.when = key, label, run, when
        self.style, self.confirm, self.ask, self.role = style, confirm, ask, role
        self.switch = switch   # for own roles, when it is another one than that of the section


class Rows:
    """A table of lines inside a form, for example the stops of a trip."""

    def __init__(self, field, title, columns, add='Add a line', locked=None, help='', ordered=False, replace=False, start=0, shown=None, more=()):
        self.field, self.title, self.columns, self.add = field, title, columns, add
        self.locked, self.help, self.ordered, self.replace, self.start = locked, help, ordered, replace, start
        self.shown = shown
        self.more = more   # columns that stay out of sight until somebody asks for them


class Board:
    """A second way to look at a list: one column for every state.

    `columns` holds (value, name, colour, action): a card that is moved to a column runs that action of the section,
    so moving a card can never do more than its button. `last` are the columns with finished things, newest first."""

    def __init__(self, field, columns, last=(), order=None, first=False, add=False):
        self.field, self.columns, self.last, self.order, self.first, self.add = field, columns, last, order, first, add


class Section:
    def __init__(self, key, label, model, columns, **kw):
        self.key, self.label, self.model, self.columns = key, label, model, columns
        self.one = kw.pop('one', label.rstrip('s'))
        self.icon = kw.pop('icon', 'fa-circle-o')
        self.menu = kw.pop('menu', '')             # the entry in the side menu; sections with the same one share a page with tabs
        self.role = kw.pop('role', 'manager')
        self.also = kw.pop('also', ())             # other roles that may use it, each with its own access rules
        self.intro = kw.pop('intro', '')
        self.empty = kw.pop('empty', 'Nothing here yet.')
        self.domain = kw.pop('domain', lambda env: [])
        self.tabs = kw.pop('tabs', [])
        self.filters = kw.pop('filters', [])       # a second choice next to the tabs, same form
        self.search = kw.pop('search', ['name'])
        self.order = kw.pop('order', None)
        self.tab_order = kw.pop('tab_order', {})
        self.context = kw.pop('context', {})
        self.form = kw.pop('form', [])             # [(heading, [fields], shown(rec) or None)]
        self.labels = kw.pop('labels', {})
        self.hints = kw.pop('hints', {})
        self.required = set(kw.pop('required', ()))
        self.optional = set(kw.pop('optional', ()))   # may stay empty on the page, before_save fills them in
        self.locked = kw.pop('locked', None)       # (rec) -> True, False or a set of locked fields
        self.secret = set(kw.pop('secret', ()))
        self.options = kw.pop('options', {})       # field -> (rec) -> domain
        self.rows = kw.pop('rows', [])
        self.actions = kw.pop('actions', [])
        self.create = kw.pop('create', True)
        self.delete = kw.pop('delete', None)       # (rec) -> bool
        self.badges = kw.pop('badges', {})
        self.extra = kw.pop('extra', None)         # template under the form
        self.values = kw.pop('values', None)       # (rec) -> values for that template
        self.title = kw.pop('title', None)
        self.before_save = kw.pop('before_save', None)
        self.after_save = kw.pop('after_save', None)
        self.count = kw.pop('count', None)         # (env) -> number shown in the menu
        self.opens = kw.pop('opens', None)         # list rows open in another section
        self.history = kw.pop('history', False)
        self.list_actions = kw.pop('list_actions', [])
        self.export = kw.pop('export', True)
        self.single = kw.pop('single', False)      # one page instead of a list, for settings
        self.hidden_options = kw.pop('hidden_options', {})
        self.cards = kw.pop('cards', None)         # (records) -> what a list shows with pictures, instead of a table
        self.look = kw.pop('look', 'lines')        # 'lines' under each other, or 'grid' with large pictures
        self.waiting = kw.pop('waiting', None)     # tab where every line gets its answer buttons
        self.summary = kw.pop('summary', None)     # (env) -> [(label, value, note)] above the list
        self.above = kw.pop('above', None)         # template between the heading and the list, first tab only
        self.above_values = kw.pop('above_values', None)
        self.steps = kw.pop('steps', None)         # (rec) -> (names with icons, where we are)
        self.needs = ()                            # switches of an own role that open it, see SWITCH_OF in admin_sections
        self.change = ''                           # the switch that is needed for its buttons
        self.board = kw.pop('board', None)         # Board, the same records in columns
        assert not kw, kw


def has_role(user, role):
    return user.has_group('fleetops.group_fleetops_' + role)


def can(user, switch):
    """Is this switched on for somebody with a role that the owner made?"""
    return user.has_group('fleetops.group_can_' + switch)


def words_domain(names, text):
    """Every word must be in one of the fields, so "Kathmandu Pokhara" finds a trip between the two."""
    domain = []
    for word in [w for w in text.split() if w.lower() != 'to'][:6] or [text]:
        domain += ['|'] * (len(names) - 1) + [(name, 'ilike', word) for name in names]
    return domain


def hello():
    hour = datetime.now(pytz.timezone(user_zone())).hour
    return 'Good %s, %s' % ('morning' if 4 <= hour < 12 else 'afternoon' if 12 <= hour < 17 else 'evening', request.env.user.name.split()[0])


def user_zone():
    name = request.env.user.tz or request.cookies.get('tz') or 'UTC'
    return name if name in pytz.all_timezones_set else 'UTC'


# What a one-click answer says when the action has no message of its own
SAID = {'approve': 'Approved.', 'reject': 'Rejected.', 'reassign': 'The vehicle is out of service.', 'override': 'The trip may go.',
        'wait': 'The driver is told to wait there.', 'retry': 'The driver is told to come back later.',
        'skip': 'The driver is told to skip this stop.', 'return': 'The driver is told to bring the cargo back.'}


def picture(rec, kind=None):
    """What stands for this record: its own photo, a drawing of the vehicle type, or the initials."""
    rec = rec.sudo().with_context(bin_size=True)
    if 'photo' in rec._fields and rec.photo:
        return {'src': '/web/image/%s/%d/photo/512x512?unique=%d' % (rec._name, rec.id, int(rec.write_date.timestamp())), 'photo': True, 'person': rec._name != 'fleetops.vehicle'}
    if rec._name == 'fleetops.vehicle' or kind:
        return {'src': '/fleetops/static/src/img/%s.svg' % (kind or rec.vehicle_type or 'truck'), 'photo': False}
    words = [w for w in re.split(r'[^\w]+', rec.display_name or '') if w]
    return {'initials': ''.join(w[0] for w in (words[:1] + words[1:][-1:])).upper() or '+', 'tone': (rec._origin.id or 0) % 5}


def many(count, word):
    """1 trip, 2 trips"""
    return '%d %s%s' % (count, word, '' if count == 1 else 's')


def show(rec, name):
    """A value as text, the same everywhere."""
    field, value = rec._fields[name], rec[name]
    if field.type == 'boolean':
        return 'Yes' if value else 'No'
    if field.type in ('float', 'monetary'):
        currency = rec[field.get_currency_field(rec)] if field.type == 'monetary' else None
        return currency.format(value) if currency else '{:,.10g}'.format(round(value, 2) if not (field.name in ('lat', 'lng')) else value)
    if field.type == 'integer':
        return '{:,}'.format(value)
    if not value:
        return ''
    if field.type == 'selection':
        return dict(field._description_selection(rec.env)).get(value, value)
    if field.type == 'many2one':
        return value.sudo().display_name
    if field.type in ('many2many', 'one2many'):
        return ', '.join(value.sudo().mapped('display_name'))
    if field.type == 'date':
        return format_date(rec.env, value, date_format='d MMM yyyy')
    if field.type == 'datetime':
        this_year = value.year == fields.Datetime.now().year
        return format_datetime(rec.env, value, tz=user_zone(), dt_format='d MMM, h:mm a' if this_year else 'd MMM yyyy, h:mm a')
    return str(value)


def raw(rec, name):
    """A value as an input field wants it."""
    field, value = rec._fields[name], rec[name]
    if field.type == 'many2one':
        return value.id or ''
    if field.type == 'many2many':
        return value.ids
    if field.type == 'boolean':
        return bool(value)
    if field.type in NUMBERS:
        return '%.10g' % value if value else ('0' if rec.id else '')
    if not value:
        return ''
    if field.type == 'date':
        return fields.Date.to_string(value)
    if field.type == 'datetime':
        return pytz.utc.localize(value).astimezone(pytz.timezone(user_zone())).strftime('%Y-%m-%dT%H:%M')
    return value


def parse(env, field, text, choices=None):
    """Text from a form as a value for the database. Raises a clear message when it makes no sense."""
    label = field.string
    text = text.strip() if isinstance(text, str) else text
    if field.type == 'boolean':
        return text in ('1', 'on', 'true', True)
    if field.type in NUMBERS:
        try:
            number = float((text or '0').replace(',', ''))
        except ValueError:
            raise UserError("%s must be a number." % label)
        if not abs(number) < 1e12:   # also refuses "nan" and "inf"
            raise UserError("%s is too large." % label)
        return int(number) if field.type == 'integer' else number
    if field.type == 'many2many':
        ids = {int(t) for t in text if str(t).isdigit()}
        return sorted(ids & set(choices.ids))
    if not text:
        return False
    if field.type == 'many2one':
        found = choices.filtered(lambda r: str(r.id) == text)
        if not found:
            raise UserError("%s: please choose something from the list." % label)
        return found.id
    if field.type == 'selection':
        if text not in dict(field._description_selection(env)):
            raise UserError("%s: please choose something from the list." % label)
        return text
    if field.type == 'date':
        try:
            return datetime.strptime(text, '%Y-%m-%d').date()
        except ValueError:
            raise UserError("%s is not a valid date." % label)
    if field.type == 'datetime':
        try:
            local = datetime.strptime(text[:16], '%Y-%m-%dT%H:%M')
        except ValueError:
            raise UserError("%s is not a valid date and time." % label)
        return pytz.timezone(user_zone()).localize(local).astimezone(pytz.utc).replace(tzinfo=None)
    return text.replace('\r\n', '\n')[:5000]


def read_upload(upload):
    """(base64, name) of an uploaded photo or PDF. Anything else is refused by looking at its content."""
    data = upload.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise UserError("This file is too big. The limit is 10 MB.")
    for start, ending in FILE_TYPES:
        if data.startswith(start):
            stem = (upload.filename or 'file').rsplit('.', 1)[0][:80] or 'file'
            return base64.b64encode(data), stem + ending
    raise UserError("Only photos (JPG or PNG) and PDF files can be added.")


class Engine:
    """What the company pages and the platform pages have in common."""
    area = ''            # start of every address
    sections = {}
    layout = 'fleetops.admin_layout'

    # ---------------- who may come in ----------------
    def _denied(self):
        """None when the person may use this area, otherwise where they belong."""
        raise NotImplementedError

    def _gone(self):
        raise NotFound()

    def _section(self, key):
        section = self.sections.get(key)
        return section if section and self._for_me(section) else None

    def _for_me(self, section):
        user = request.env.user
        return has_role(user, section.role) or any(has_role(user, role) for role in section.also) or any(can(user, s) for s in section.needs)

    def _search_in(self, section):
        """The search leaves out words of records that this person may not read."""
        Model = self._model(section)
        return [n for n in section.search if '.' not in n or request.env[Model._fields[n.split('.')[0]].comodel_name].has_access('read')]

    def _may_act(self, section, act=None):
        """Buttons need their owner role or, for own roles, the right switch."""
        user = request.env.user
        if act and act.role:
            return has_role(user, act.role)
        if not has_role(user, 'custom'):
            return True
        switch = act and act.switch or section.change
        return bool(switch) and can(user, switch)

    def _count(self, section):
        """What waits here, for people who can answer it."""
        return section.count(request.env) if section.count and self._may_act(section) else 0

    def _model(self, section):
        return request.env[section.model].with_context(**section.context)

    def _find(self, section, rec_id):
        """Through a search, so that the record rules and the filter of the screen both count."""
        return self._model(section).search(section.domain(request.env) + [('id', '=', rec_id)], limit=1)

    def _may(self, section, rec, operation):
        try:
            (rec or self._model(section)).check_access(operation)
        except AccessError:
            return False
        return True

    # ---------------- messages after an action ----------------
    def _tell(self, text, kind='success'):
        request.session['fleet_note'] = [kind, str(text)]

    def _render(self, template, values=None):
        note = request.session.pop('fleet_note', None)
        return request.render(template, dict(self._shell(), note=note, **(values or {})))

    def _opens(self, key, change=False):
        """For links between screens: can this person open that one, or change something there?"""
        section = self.sections.get(key)
        return bool(section and self._for_me(section) and (not change or self._may_act(section)))

    def _shell(self):
        user = request.env.user
        menu = []
        here = '/fleet/chat' if request.httprequest.path.startswith('/fleet/chat') else request.httprequest.path
        for section in self.sections.values():
            if not section.menu or not self._for_me(section):
                continue
            if not menu or menu[-1]['title'] != section.menu:
                menu.append({'title': section.menu, 'items': [], 'icon': section.icon, 'url': '%s/%s' % (self.area, section.key)})
            menu[-1]['items'].append({'key': section.key, 'label': section.label, 'icon': section.icon,
                                      'url': '%s/%s' % (self.area, section.key),
                                      'count': self._count(section)})
        self._more_items(menu)
        for group in menu:
            group['active'] = any(here == i['url'] or here.startswith(i['url'] + '/') for i in group['items'])
        pages = self._pages()
        waiting = sum(i['count'] for g in menu for i in g['items'])
        link = lambda url, label, icon: {'url': url, 'label': label, 'icon': icon, 'active': here == url or (url != self.area and here.startswith(url + '/')),   # noqa: E731
                                         'waiting': url.endswith('/approvals'), 'count': waiting if url.endswith('/approvals') else 0}
        groups = [{'url': g['url'], 'label': g['title'], 'icon': g['icon'], 'active': g['active'], 'waiting': False, 'unread': 'unread' in g,
                   'count': g['unread'] if 'unread' in g else g['items'][0]['count'] if len(g['items']) == 1 else 0} for g in menu]
        end = [link(*p) for p in pages['end']]
        side = [[link(*p) for p in pages['top']], [g for g in groups if g['label'] != 'Settings'], end[:1] + [g for g in groups if g['label'] == 'Settings'] + end[1:]]
        beside = next((g['items'] for g in menu if len(g['items']) > 1 and here in [i['url'] for i in g['items']]), [])
        return {'opens': self._opens, 'beside': beside, 'side': side, 'picture': picture, 'waiting': waiting, 'area': self.area, 'menu': menu, 'here': here, 'user_role': user._get_fleetops_role(),
                'show': show, 'area_name': self._area_name()}

    def _area_name(self):
        return request.env.company.name

    def _pages(self):
        """Menu entries that are not a section."""
        return {'top': [], 'end': []}

    def _more_items(self, menu):
        """Pages that share a menu entry with sections, but are not a section themselves."""

    def _waiting(self):
        """How many things wait for an answer, the same number as in the menu."""
        return sum(self._count(s) for s in self.sections.values() if s.count and s.menu and self._for_me(s))

    def _waiting_rows(self):
        """The same for the bell, one line for each part."""
        counts = [(s, self._count(s)) for s in self.sections.values() if s.count and s.menu and self._for_me(s)]
        return [{'url': '%s/%s' % (self.area, s.key), 'icon': s.icon, 'text': s.label, 'note': '%d waiting' % n} for s, n in counts if n]

    def _search(self, text, limit):
        """Every screen this person may open, each with its own filter and access rules."""
        groups = []
        for section in self.sections.values():
            if not section.menu or not self._for_me(section):
                continue
            found = self._model(section).search(section.domain(request.env) + words_domain(self._search_in(section), text), order=section.order, limit=limit)
            cards = section.cards(found) if section.cards else [{'rec': r, 'title': r.display_name, 'sub': next((r[n].display_name for n in ('customer_id', 'vehicle_id', 'shipment_id') if n in r._fields and r[n]), '')} for r in found]
            groups.append({'name': section.label, 'rows': [{'url': self._address(section, c['rec']), 'pic': c.get('pic'), 'icon': '' if c.get('pic') else section.icon,
                                                           'title': c['title'], 'sub': c.get('sub') or ''} for c in cards]})
        return groups

    def _answers_for(self, section, records):
        """The same records with their answer buttons, for the tab where something waits."""
        return []

    # ---------------- list ----------------
    def _list(self, section, tab=None, q='', page=1, **kw):
        env = request.env
        Model = self._model(section)
        base = section.domain(env)
        words = (q or '').strip()[:80]
        found = list(base)
        if words:
            names = self._search_in(section)
            found += ['|'] * (len(names) - 1) + [(name, 'ilike', words) for name in names]
        kind = next((f for f in section.filters if f[0] == kw.get('kind')), None)
        if kind:
            found += kind[2]
        tabs, current, found_any = [], None, False
        for key, label, domain in section.tabs:
            tabs.append({'key': key, 'label': label, 'count': Model.search_count(found + domain)})
            if key == tab or (not tab and (not current or (words and not found_any)) and (not words or tabs[-1]['count'])):
                current = (key, domain)   # a search without a tab opens the first one with a result
            found_any = any(t['count'] for t in tabs)
        if section.tabs and not current:
            current = (section.tabs[0][0], section.tabs[0][2])
        if self._as_board(section, kw.get('view'), tab, kw.get('csv')):
            return self._render('fleetops.admin_board', {
                'section': section, 'q': words, 'kind': kind[0] if kind else '', 'base': '%s/%s' % (self.area, section.key), 'as_board': True, 'summary': [], 'first_tab': False,
                'can_create': section.create and section.form and self._may(section, None, 'create'), 'lanes': self._lanes(section, Model, found), 'tabs': []})
        domain = found + (current[1] if current else [])
        columns = [c for c in section.columns if self._readable(Model, c)]
        if kw.get('csv') and section.export:
            return self._csv(section, Model.search(domain, order=section.order, limit=5000), columns)
        total = Model.search_count(domain)
        try:
            page = max(1, min(int(page), (total - 1) // PAGE + 1 if total else 1))
        except ValueError:
            page = 1
        records = Model.search(domain, order=section.tab_order.get(current[0] if current else None, section.order), limit=PAGE, offset=(page - 1) * PAGE)
        target = section.opens or section.key
        first_tab = not words and page == 1 and (not tabs or current[0] == tabs[0]['key'])
        extra = section.above_values(env) if section.above and section.above_values and first_tab else {}
        return self._render('fleetops.admin_list', {
            'as_board': False, 'section': section, 'records': records, 'columns': columns, 'tabs': tabs, 'tab': current and current[0], 'q': words, 'kind': kind[0] if kind else '',
            'label_of': lambda name: self._label(section, Model, name), 'page': page, 'pages_total': (total - 1) // PAGE + 1 if total else 1,
            'total': total, 'base': '%s/%s' % (self.area, section.key), 'open_base': '%s/%s' % (self.area, target),
            'can_create': section.create and section.form and self._may(section, None, 'create'),
            'name_of': lambda r: self._title(section, r), 'numbers': NUMBERS, 'first_tab': first_tab,
            'answers': self._answers_for(section, records) if section.waiting and current and current[0] == section.waiting else [],
            'cards': section.cards(records) if section.cards else None, 'summary': section.summary(env) if section.summary else [], **extra})

    def _as_board(self, section, view, tab, csv):
        """The last choice is remembered for each list. A link to one tab always opens the list."""
        if not section.board:
            return False
        chosen = dict(request.session.get('fleet_views') or {})
        if view in ('board', 'list') and chosen.get(section.key) != view:
            request.session['fleet_views'] = dict(chosen, **{section.key: view})
        elif not view:
            view = 'list' if tab or csv else chosen.get(section.key, 'board' if section.board.first else 'list')
        return view == 'board'

    def _lanes(self, section, Model, found):
        lanes, board = [], section.board
        for value, name, colour, _action in board.columns:
            domain = found + [(board.field, '=', value)]
            order = section.order if value in board.last else board.order or section.order
            records = Model.search(domain, order=order, limit=12 if value in board.last else 40)
            cards = section.cards(records)
            for card in cards:
                acts = {a['key']: a for a in self._actions(section, card['rec']) if a['ask'] is None}
                card['moves'] = [{'to': to, 'name': label, 'key': key, 'confirm': acts[key]['confirm']} for to, label, _c, key in board.columns if key in acts and to != value]
            lanes.append({'value': value, 'name': name, 'colour': colour, 'total': Model.search_count(domain), 'cards': cards})
        return lanes

    def _csv(self, section, records, columns):
        def safe(text):   # a spreadsheet must not run a customer's name as a formula
            return "'" + text if text[:1] in ('=', '+', '-', '@', '\t', '\r') and not PHONE.match(text) else text
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow([self._label(section, records, c) for c in columns])
        for rec in records:
            writer.writerow([rec[c] if rec._fields[c].type in NUMBERS else safe(show(rec, c)) for c in columns])
        return request.make_response('\ufeff' + out.getvalue(), headers=[
            ('Content-Type', 'text/csv; charset=utf-8'), ('Cache-Control', 'no-store'),
            ('Content-Disposition', 'attachment; filename="%s.csv"' % section.key)])

    # ---------------- form ----------------
    def _readable(self, model, name):
        groups = model._fields[name].groups
        return not groups or request.env.user.has_groups(groups)

    def _label(self, section, model, name):
        return section.labels.get(name) or model._fields[name].string

    def _address(self, section, rec):
        base = '%s/%s' % (self.area, section.key)
        return base if section.single or not rec.id else '%s/%d' % (base, rec.id)

    def _title(self, section, rec):
        if section.single:
            return section.label
        if not rec.id:
            return 'New %s' % section.one.lower()
        return section.title(rec) if section.title else rec.display_name

    def _choices(self, section, rec, name, options=None):
        field = rec._fields[name]
        Comodel = request.env[field.comodel_name]
        custom = (options or section.options).get(name)
        if custom:
            domain = custom(rec)
        elif 'company_id' in Comodel._fields:
            domain = [('company_id', 'in', (False, request.env.company.id))]
        else:
            domain = []
        return Comodel.search(domain, limit=1000) | rec[name].filtered('id')

    def _locked(self, section, rec):
        """All fields (True) or a set of names that cannot be changed now."""
        if not self._may(section, rec if rec.id else None, 'write' if rec.id else 'create'):
            return True
        return (section.locked(rec) if section.locked else False) or set()

    def _field(self, section, rec, name, locked, posted=None):
        field = rec._fields[name]
        fixed = locked is True or name in locked
        info = {'name': name, 'type': field.type, 'label': self._label(section, rec, name), 'fixed': fixed,
                'hint': section.hints.get(name) or field.help or '', 'required': (field.required or name in section.required) and name not in section.optional,
                'secret': name in section.secret, 'image': isinstance(field, fields.Image), 'text': '' if name in section.secret else show(rec, name) if field.type != 'binary' else ''}
        if name in section.secret:
            info['saved'] = bool(rec[name])
            info['value'] = ''
        elif field.type == 'binary':
            info['saved'] = bool(rec.id and rec[name])
            info['url'] = '/web/%s/%s/%d/%s' % ('image' if info['image'] else 'content', rec._name, rec.id, name) if info['saved'] else ''
        else:
            info['value'] = raw(rec, name)
            if posted is not None and not fixed:
                if field.type == 'many2many':
                    info['value'] = [int(v) for v in request.httprequest.form.getlist(name) if v.isdigit()]
                elif field.type == 'boolean':
                    info['value'] = bool(posted.get(name))
                elif name in posted:
                    info['value'] = posted[name]
        if not fixed:
            if field.type == 'selection':
                hidden = section.hidden_options.get(name, ())
                hidden = hidden(rec) if callable(hidden) else hidden
                info['options'] = [o for o in field._description_selection(rec.env) if o[0] not in hidden]
            elif field.type in ('many2one', 'many2many'):
                info['options'] = [(c.id, c.display_name) for c in self._choices(section, rec, name)]
        return info

    def _row_table(self, section, rec, rows, locked, posted=None):
        Child = request.env[rec._fields[rows.field].comodel_name]
        lines = rec[rows.field]
        if rows.ordered:
            lines = lines.sorted(lambda s: (s.sequence, s.id))
        fixed = locked is True or rows.field in locked or bool(rows.locked and rows.locked(rec)) \
            or not self._may_child(Child, 'write')
        columns = []
        for name in rows.columns:
            field = Child._fields[name]
            column = {'name': name, 'label': section.labels.get('%s.%s' % (rows.field, name)) or field.string, 'type': field.type, 'more': name in rows.more}
            if field.type == 'selection':
                column['options'] = field._description_selection(rec.env)
            elif field.type == 'many2one':
                column['options'] = [(c.id, c.display_name) for c in self._row_choices(section, rec, rows, name)]
            columns.append(column)
        if posted is not None and not fixed:
            table = [{'id': line.get('id', ''), 'values': line} for line in self._posted_rows(rows)]
        else:
            table = [{'id': line.id or '', 'values': {c['name']: raw(line, c['name']) for c in columns},
                      'texts': {c['name']: show(line, c['name']) for c in columns}} for line in lines]
            if rows.replace:
                self._fill_links(lines, table)
            if not table and not fixed and rows.start:
                table = [{'id': '', 'values': dict(v)} for v in self._first_rows(rec, rows)]
        return {'field': rows.field, 'title': rows.title, 'help': rows.help, 'columns': columns, 'lines': table,
                'fixed': fixed, 'more': bool(rows.more), 'add': rows.add, 'ordered': rows.ordered}

    def _may_child(self, Child, operation):
        try:
            Child.check_access(operation)
        except AccessError:
            return False
        return True

    def _fill_links(self, lines, table):
        """The pickup a drop-off belongs to, as its number in the list."""
        ids = lines.ids
        for line, row in zip(lines, table):
            number = ids.index(line.pickup_id.id) + 1 if line.pickup_id.id in ids else ''
            row['values']['from_no'] = number
            row['texts']['from_no'] = str(number)

    def _first_rows(self, rec, rows):
        first = {'kind': 'pickup', 'location_id': rec.origin_id.id or '', 'weight': raw(rec, 'weight') if rec.weight else ''}
        last = {'kind': 'dropoff', 'location_id': rec.destination_id.id or '', 'weight': first['weight'],
                'leg_km': raw(rec, 'distance_km') if rec.distance_km else ''}
        return [first, last]

    def _row_choices(self, section, rec, rows, name):
        Child = request.env[rec._fields[rows.field].comodel_name]
        custom = section.options.get('%s.%s' % (rows.field, name))
        domain = custom(rec) if custom else [('company_id', 'in', (False, request.env.company.id))]
        return request.env[Child._fields[name].comodel_name].search(domain, limit=1000) | rec[rows.field].mapped(name)

    def _posted_rows(self, rows):
        """Lines in the order of the page: names look like rows.stop_ids.3.weight."""
        lines, start = {}, 'rows.%s.' % rows.field
        for key, value in request.httprequest.form.items():
            if key.startswith(start):
                number, _dot, name = key[len(start):].partition('.')
                if name and number.isdigit():
                    lines.setdefault(number, {})[name] = value
        lines.pop('9999', None)   # the empty example line
        if len(lines) > MAX_ROWS:
            raise UserError("That is too many lines.")
        return list(lines.values())

    def _form(self, section, rec, error=None, posted=None):
        locked = self._locked(section, rec)
        groups = []
        for heading, names, shown in section.form:
            if shown and not shown(rec):
                continue
            items = [self._field(section, rec, n, locked, posted) for n in names if self._readable(rec, n)]
            if items:
                groups.append({'heading': heading, 'fields': items})
        tables = [self._row_table(section, rec, r, locked, posted) for r in section.rows if not r.shown or r.shown(rec)]
        can_save = any(not f['fixed'] for g in groups for f in g['fields']) or any(not t['fixed'] for t in tables)
        values = {
            'section': section, 'rec': rec, 'groups': groups, 'tables': tables, 'error': error, 'can_save': can_save,
            'title': self._title(section, rec), 'base': '%s/%s' % (self.area, section.key), 'address': self._address(section, rec), 'actions': self._actions(section, rec),
            'can_note': self._may(section, rec if rec.id else None, 'write' if rec.id else 'create'),
            'can_delete': bool(rec.id and section.delete and section.delete(rec) and self._may(section, rec, 'unlink')),
            'steps': section.steps(rec) if section.steps and rec.id else None, 'badge': self._badge(section, rec), 'history': self._history(section, rec), 'today': fields.Date.context_today(rec)}
        if section.values:
            values.update(section.values(rec) or {})
        values.update(self._form_extra(section))
        response = self._render('fleetops.admin_form', values)
        if error:
            response.status_code = 422
        return response

    def _form_extra(self, section):
        return {}

    def _badge(self, section, rec):
        if rec.id:
            for name in section.badges:
                return {'text': show(rec, name), 'style': section.badges[name].get(rec[name], 'grey')}
        return None

    def _history(self, section, rec):
        if not section.history or not rec.id:
            return None
        return rec.message_ids.filtered(lambda m: m.body and m.body != '<p></p>')[:25]

    def _actions(self, section, rec):
        if not rec.id:
            return []
        found = []
        for act in section.actions:
            if not self._may_act(section, act) or (act.when and not act.when(rec)):
                continue
            found.append({'uid': '%s_%d_%s' % (section.key, rec.id, act.key), 'key': act.key, 'label': act.label, 'style': act.style, 'confirm': act.confirm,
                          'ask': act.ask(rec) if act.ask else None})
        return found

    def _values(self, section, rec, post):
        """What was changed on the page, checked and converted. Fields that are not on the page are ignored."""
        env, form = request.env, request.httprequest.form
        locked, vals = self._locked(section, rec), {}
        if locked is True:
            raise AccessError("You cannot change this.")
        for _heading, names, shown in section.form:
            if shown and not shown(rec):
                continue
            for name in names:
                field = rec._fields[name]
                if name in locked or not self._readable(rec, name):
                    continue
                if field.type == 'binary':
                    upload = request.httprequest.files.get(name)
                    if upload and upload.filename:
                        vals[name], filename = read_upload(upload)
                        for extra in (name + '_filename', 'filename'):
                            if extra in rec._fields:
                                vals[extra] = filename
                                break
                    continue
                if field.type not in ('boolean', 'many2many') and name not in form:
                    continue
                if name in section.secret:
                    if (form.get(name) or '').strip():
                        vals[name] = form[name].strip()
                    continue
                if field.type in ('many2one', 'many2many'):
                    text = form.getlist(name) if field.type == 'many2many' else form[name]
                    value = parse(env, field, text, self._choices(section, rec, name))
                else:
                    value = parse(env, field, form.get(name))
                if not value and field.type not in ('boolean',) + NUMBERS and (field.required or name in section.required) and name not in section.optional:
                    raise UserError("Please fill in: %s." % self._label(section, rec, name))
                if field.type == 'many2many':
                    if not rec.id or set(value) != set(rec[name].ids):
                        vals[name] = [(6, 0, value)]
                elif rec.id and raw(rec, name) == (raw_value(field, value)):
                    continue
                else:
                    vals[name] = value
        for rows in section.rows:
            if rows.shown and not rows.shown(rec):
                continue
            Child = env[rec._fields[rows.field].comodel_name]
            if ('rows.%s' % rows.field) not in form or rows.field in locked or (rows.locked and rows.locked(rec)) \
                    or not self._may_child(Child, 'write'):
                continue
            commands = self._row_commands(section, rec, rows, Child)
            if commands:
                vals[rows.field] = commands
        return vals

    def _row_commands(self, section, rec, rows, Child):
        current = {str(line.id): line for line in rec[rows.field] if line.id}
        choices = {n: self._row_choices(section, rec, rows, n) for n in rows.columns if Child._fields[n].type == 'many2one'}
        lines, changed = [], False
        for position, posted in enumerate(self._posted_rows(rows), 1):
            old = current.get(posted.get('id') or '')
            line = {}
            for name in rows.columns:
                if Child._fields[name].compute and not Child._fields[name].inverse:
                    continue
                line[name] = parse(request.env, Child._fields[name], posted.get(name), choices.get(name))
                if Child._fields[name].required and not line[name] and Child._fields[name].type not in NUMBERS + ('boolean',):
                    raise UserError("%s, line %d: please fill in %s." % (rows.title, position, Child._fields[name].string.lower()))
            if rows.ordered:
                line['sequence'] = position * 10
            lines.append((old, line))
        if rows.replace:
            # Stops point at each other, so a changed route is written again as a whole.
            old_lines = rec[rows.field].sorted(lambda s: (s.sequence, s.id)) if rec.id else Child
            before = [{n: raw(line, n) for n in rows.columns} for line in old_lines]
            ids = old_lines.ids
            for line, row in zip(old_lines, before):
                row['from_no'] = str(ids.index(line.pickup_id.id) + 1) if line.pickup_id.id in ids else '0'
            after = [{n: raw_value(Child._fields[n], line[n]) for n in rows.columns} for _old, line in lines]
            if before == after:
                return []
            return [(2, i) for i in ids] + [(0, 0, line) for _old, line in lines]
        commands, kept = [], set()
        for old, line in lines:
            if old:
                kept.add(old.id)
                diff = {n: v for n, v in line.items() if raw(old, n) != raw_value(old._fields[n], v)}
                if diff:
                    commands.append((1, old.id, diff))
            else:
                commands.append((0, 0, line))
        return [(2, line.id) for line in current.values() if line.id not in kept] + commands

    # ---------------- saving ----------------
    def _guard(self, work):
        """(result, None) or (None, what went wrong). A step that was undone may have changed who may do what for a moment, so forget that too."""
        result, error = self._attempt(work)
        if error:
            request.env.invalidate_all()
            request.env.registry.clear_cache()
        return result, error

    def _attempt(self, work):
        """Run a change completely or not at all. Returns (result, message for the person)."""
        try:
            with request.env.cr.savepoint():
                return work(), None
        except AccessError as exc:
            return None, str(exc.args[0]) if len(str(exc.args[0])) < 200 else 'You are not allowed to do this.'
        except (UserError, ValidationError, MissingError) as exc:
            return None, str(exc.args[0])
        except psycopg2.errors.ForeignKeyViolation:
            return None, 'This is still used somewhere else, so it cannot be removed.'
        except psycopg2.errors.UniqueViolation:
            return None, 'This already exists.'
        except psycopg2.errors.NotNullViolation:
            return None, 'Please fill in every field that is marked with *.'

    def _new(self, section, query):
        """An empty record with the usual starting values; a link may fill in some fields."""
        Model = self._model(section)
        names = [n for _h, group, _s in section.form for n in group]
        start = Model.default_get(names)
        for name in names:
            field = Model._fields[name]
            if query.get(name) and field.type in ('many2one', 'selection', 'char'):
                try:
                    start[name] = parse(request.env, field, query[name],
                                        self._choices(section, Model.new({}), name) if field.type == 'many2one' else None)
                except UserError:
                    pass
        return Model.new(start)

    def _save(self, section, rec, post):
        def work():
            target = rec
            vals = self._values(section, rec, post)
            told = section.before_save(rec, vals) if section.before_save else None
            if not rec.id:
                for name in [n for _h, group, _s in section.form for n in group if n in section.required]:
                    if not vals.get(name) and rec._fields[name].type not in ('binary',):
                        raise UserError("Please fill in: %s." % self._label(section, rec, name))
                target = self._model(section).create(vals)
            elif vals:
                rec.write(vals)
            said = section.after_save(target, vals) if section.after_save else None
            target.env.flush_all()
            return target, ' '.join(filter(None, ['Saved.', told, said if isinstance(said, str) else None]))
        saved, error = self._guard(work)
        if error:
            return self._form(section, rec if rec.id else self._new(section, {}), error=error, posted=post)
        self._tell(saved[1])
        return request.redirect(self._address(section, saved[0]))

    def _do(self, section, rec, key, post):
        act = next((a for a in section.actions if a.key == key), None)
        if not act or not self._may_act(section, act):
            raise NotFound()
        back = self._address(section, rec)
        if act.when and not act.when(rec):
            self._tell('This is no longer possible. The page now shows the current state.', 'warning')
            return request.redirect(back)

        def work():
            answers = self._answers(act.ask(rec), post) if act.ask else {}
            result = act.run(rec, answers)
            request.env.flush_all()
            return result
        result, error = self._guard(work)
        if error:
            self._tell(error, 'danger')
            return request.redirect(back)
        return request.redirect(self._after(result, back))

    def _answers(self, questions, post):
        found = {}
        for item in questions:
            text = (post.get(item['name']) or '').strip()[:1000]
            if item.get('required') and not text:
                raise UserError("Please fill in: %s." % item['label'])
            if item['type'] == 'select' and text and text not in [str(o[0]) for o in item['options']]:
                raise UserError("%s: please choose something from the list." % item['label'])
            if item['type'] == 'number':
                try:
                    number = float(text.replace(',', '') or 0)
                except ValueError:
                    raise UserError("%s must be a number." % item['label'])
                if not abs(number) < 1e12:
                    raise UserError("%s is too large." % item['label'])
                found[item['name']] = number
                continue
            found[item['name']] = text
        return found

    def _after(self, result, back):
        """Where to go after an action: an Odoo action is translated into one of these pages."""
        if isinstance(result, str) and result.startswith(self.area):
            return result
        if isinstance(result, str):
            self._tell(result)
            return back
        if isinstance(result, dict):
            if result.get('tag') == 'display_notification':
                self._tell(result['params'].get('message') or 'Done.')
                return back
            for section in self.sections.values():
                if section.model == result.get('res_model') and result.get('res_id') and not section.opens:
                    self._tell('Done.')
                    return '%s/%s/%d' % (self.area, section.key, result['res_id'])
        self._tell('Done.')
        return back

    # ---------------- addresses, used by both areas ----------------
    def _serve_list(self, key, query):
        section = self._section(key)
        return self._list(section, **query) if section else self._gone()

    def _serve_new(self, key, post):
        section = self._section(key)
        if not section or not section.create or not section.form or not self._may(section, None, 'create'):
            raise NotFound()
        rec = self._new(section, post if request.httprequest.method == 'GET' else {})
        return self._save(section, rec, post) if request.httprequest.method == 'POST' else self._form(section, rec)

    def _serve_record(self, key, rec_id, post):
        section = self._section(key)
        rec = section and self._find(section, rec_id)
        if not rec:
            raise NotFound()
        if section.opens:
            return request.redirect('%s/%s/%d' % (self.area, section.opens, rec.id))
        return self._save(section, rec, post) if request.httprequest.method == 'POST' else self._form(section, rec)

    def _serve_do(self, key, rec_id, action, post):
        section = self._section(key)
        rec = section and self._find(section, rec_id)
        if not rec:
            raise NotFound()
        if action == 'delete':
            if not section.delete or not section.delete(rec):
                raise NotFound()
            _result, error = self._guard(rec.unlink)
            self._tell(error or 'Removed.', 'danger' if error else 'success')
            return request.redirect('%s/%s%s' % (self.area, section.key, '/%d' % rec_id if error else ''))
        if action == 'note' and section.history and self._may(section, rec, 'write'):
            text = (post.get('text') or '').strip()[:2000]
            if text:
                _result, error = self._guard(lambda: rec.message_post(body=text, subtype_xmlid='mail.mt_note'))
                self._tell(error or 'Note added.', 'danger' if error else 'success')
            return request.redirect('%s/%s/%d' % (self.area, section.key, rec_id))
        done = self._do(section, rec, action, post)
        if not post.get('inline'):
            return done
        # Answered in place: the page stays where it is and only shows the message.
        kind, text = request.session.pop('fleet_note', None) or ['success', SAID.get(action, 'Done.')]
        shell = self._shell()
        return request.make_json_response({'ok': kind == 'success', 'text': text, 'waiting': shell['waiting'],
                                           'counts': {i['key']: i['count'] for g in shell['menu'] for i in g['items']}})


def raw_value(field, value):
    """The same form as raw(), for a value that is not on a record yet."""
    if field.type in NUMBERS:
        return '%.10g' % value if value else '0'
    if field.type == 'boolean':
        return bool(value)
    if not value:
        return ''
    if field.type == 'date':
        return fields.Date.to_string(value)
    if field.type == 'datetime':
        return pytz.utc.localize(value).astimezone(pytz.timezone(user_zone())).strftime('%Y-%m-%dT%H:%M')
    return value
