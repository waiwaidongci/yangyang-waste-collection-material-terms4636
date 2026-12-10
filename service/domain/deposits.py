"""Issue and settle deposit refund tickets against a small station float.

A resident presents a disposal slip (投放单).  Each returned piece carries a
two-yuan deposit (每件两元).  A tin lid may come back whole as one piece, or
split into a can and a lid.  A split return hands in the can before the
remaining piece, and only pieces that still assemble into the original slip
are redeemed (先退罐再交整件，只兑还能拼回原单的件).

The station keeps only a small float (站里只余两元).  When a ticket is issued
the service decides whether to guarantee a departing household a full
same-day redemption, or to reserve one piece's worth so the next registered
household can collect that day (给首户保当天全兑，还是留站款给下一户当天领).
The ticket states what can be collected today; a later ticket reads back the
remaining float.  Money left owed is claimed with the original ticket after
the station is topped up (凭原票在补款后领).  A claim or settlement is
recorded once, so retries never pay twice.
"""
import json

from ..errors import ServiceError
from . import decisions, journal, semantics

DEPOSIT_PER_PIECE = 2          # 每件两元
INITIAL_STATION_FLOAT = 2      # 站里只余两元
PIECES = ('whole', 'can', 'lid')
COMPOSITIONS = {
    'whole': ('whole',),          # 整退一件
    'split': ('can', 'lid'),      # 拆退罐和盖，先罐后盖
}
POLICIES = ('guarantee_first', 'reserve_next')


def setup(db):
    db.execute('''CREATE TABLE IF NOT EXISTS station_float(
        region TEXT PRIMARY KEY,
        balance INTEGER NOT NULL CHECK(balance >= 0),
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    ) WITHOUT ROWID''')
    db.execute('''CREATE TABLE IF NOT EXISTS station_topup(
        topup TEXT PRIMARY KEY,
        region TEXT NOT NULL,
        amount INTEGER NOT NULL CHECK(amount > 0),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    ) WITHOUT ROWID''')
    db.execute('''CREATE TABLE IF NOT EXISTS disposal_slip(
        slip TEXT PRIMARY KEY,
        household TEXT NOT NULL,
        region TEXT NOT NULL,
        material TEXT NOT NULL,
        conditions TEXT NOT NULL,
        composition TEXT NOT NULL CHECK(composition IN ('whole','split')),
        departing INTEGER NOT NULL CHECK(departing IN (0,1)),
        claim_today INTEGER NOT NULL CHECK(claim_today IN (0,1)),
        register_order INTEGER NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('open','complete')),
        case_id TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(region,register_order)
    ) WITHOUT ROWID''')
    db.execute('CREATE INDEX IF NOT EXISTS slip_queue ON disposal_slip(region,status,register_order)')
    db.execute('''CREATE TABLE IF NOT EXISTS refund_ticket(
        ticket TEXT PRIMARY KEY,
        slip TEXT NOT NULL REFERENCES disposal_slip(slip),
        region TEXT NOT NULL,
        household TEXT NOT NULL,
        entitlement INTEGER NOT NULL CHECK(entitlement >= 0),
        payable_today INTEGER NOT NULL CHECK(payable_today >= 0),
        owed INTEGER NOT NULL CHECK(owed >= 0),
        policy TEXT NOT NULL CHECK(policy IN ('guarantee_first','reserve_next')),
        claimed INTEGER NOT NULL DEFAULT 0 CHECK(claimed IN (0,1)),
        settled INTEGER NOT NULL DEFAULT 0 CHECK(settled IN (0,1)),
        created_order INTEGER NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CHECK(payable_today + owed = entitlement),
        UNIQUE(region,created_order)
    ) WITHOUT ROWID''')
    db.execute('''CREATE TABLE IF NOT EXISTS ticket_piece(
        ticket TEXT NOT NULL REFERENCES refund_ticket(ticket),
        slip TEXT NOT NULL REFERENCES disposal_slip(slip),
        position INTEGER NOT NULL,
        kind TEXT NOT NULL,
        PRIMARY KEY(ticket,kind),
        UNIQUE(slip,kind),
        UNIQUE(ticket,position)
    ) WITHOUT ROWID''')
    db.execute('''CREATE TABLE IF NOT EXISTS deposit_payment(
        ticket TEXT NOT NULL REFERENCES refund_ticket(ticket),
        stage TEXT NOT NULL CHECK(stage IN ('claim','settle')),
        amount INTEGER NOT NULL CHECK(amount >= 0),
        paid_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(ticket,stage)
    ) WITHOUT ROWID''')


def region_of(value):
    region = value.get('region')
    if region not in semantics.REGIONS[:-1]:
        raise ValueError('choose a specific collection district')
    return region


def boolean(value, label, default):
    if value is None:
        return default
    if type(value) is not bool:
        raise ValueError(f'{label} must be true or false')
    return value


def composition(value):
    value = 'whole' if value is None else value
    if value not in COMPOSITIONS:
        raise ValueError('composition must be whole or split')
    return value


def expected_kinds(row):
    return COMPOSITIONS[row['composition']]


def returned_kinds(db, slip):
    return [row['kind'] for row in db.execute(
        'SELECT kind FROM ticket_piece WHERE slip=? ORDER BY position', (slip,))]


def ticket_kinds(db, ticket):
    return [row['kind'] for row in db.execute(
        'SELECT kind FROM ticket_piece WHERE ticket=? ORDER BY position', (ticket,))]


def slip_row(db, slip):
    row = db.execute('SELECT * FROM disposal_slip WHERE slip=?', (slip,)).fetchone()
    if row is None:
        raise ServiceError(404, 'slip_unknown', 'The disposal slip is not registered')
    return row


def ticket_row(db, ticket):
    row = db.execute('SELECT * FROM refund_ticket WHERE ticket=?', (ticket,)).fetchone()
    if row is None:
        raise ServiceError(404, 'ticket_unknown', 'The deposit ticket does not exist')
    return row


def ensure_station(db, region):
    """Materialise the float row before a write; reads must not create it."""
    db.execute('INSERT OR IGNORE INTO station_float(region,balance) VALUES(?,?)',
               (region, INITIAL_STATION_FLOAT))


def station_state(db, region, exclude_ticket=None):
    """Read the float without writing, so browsing stays a pure read."""
    row = db.execute('SELECT balance FROM station_float WHERE region=?', (region,)).fetchone()
    balance = INITIAL_STATION_FLOAT if row is None else row[0]
    reserved = db.execute('''SELECT COALESCE(SUM(payable_today),0) FROM refund_ticket
        WHERE region=? AND claimed=0 AND ticket!=?''', (region, exclude_ticket or '')).fetchone()[0]
    return balance, reserved, balance - reserved


def slip_view(db, row, created=False):
    kinds = expected_kinds(row)
    returned = returned_kinds(db, row['slip'])
    return {'slip': row['slip'], 'household': row['household'], 'region': row['region'],
            'material': row['material'], 'conditions': list(json.loads(row['conditions'])),
            'composition': row['composition'], 'pieces': list(kinds), 'returned': returned,
            'remaining': list(kinds[len(returned):]), 'deposit_per_piece': DEPOSIT_PER_PIECE,
            'departing': bool(row['departing']), 'claim_today': bool(row['claim_today']),
            'status': row['status'], 'register_order': row['register_order'], 'created': created}


def ticket_view(db, row, created=False):
    balance, reserved, available = station_state(db, row['region'])
    return {'ticket': row['ticket'], 'slip': row['slip'], 'region': row['region'],
            'household': row['household'], 'pieces': ticket_kinds(db, row['ticket']),
            'entitlement': row['entitlement'], 'payable_today': row['payable_today'],
            'owed': row['owed'], 'policy': row['policy'],
            'same_day_full': row['owed'] == 0,
            'claimed': bool(row['claimed']), 'settled': bool(row['settled']),
            'station_balance': balance, 'station_reserved': reserved,
            'station_available': available, 'created': created}


def later_slip_unreserved(db, row):
    """True when a later household still wants a same-day claim and has no ticket."""
    return db.execute('''SELECT 1 FROM disposal_slip AS s WHERE s.region=? AND s.status='open'
        AND s.claim_today=1 AND s.register_order>?
        AND NOT EXISTS(SELECT 1 FROM refund_ticket AS t WHERE t.slip=s.slip)
        LIMIT 1''', (row['region'], row['register_order'])).fetchone() is not None


def earlier_slip_unreserved(db, row):
    """True when an earlier household wants a same-day claim and has no ticket.

    The first registered household keeps priority: the next household's ticket
    may only promise what is left after one piece's deposit for the head.
    """
    return db.execute('''SELECT 1 FROM disposal_slip AS s WHERE s.region=? AND s.status='open'
        AND s.claim_today=1 AND s.register_order<?
        AND NOT EXISTS(SELECT 1 FROM refund_ticket AS t WHERE t.slip=s.slip)
        LIMIT 1''', (row['region'], row['register_order'])).fetchone() is not None


def choose_policy(row, prefer):
    if prefer is not None:
        return prefer
    # A household leaving today is guaranteed a full same-day redemption;
    # otherwise the station keeps one piece's worth for the next household.
    return 'guarantee_first' if row['departing'] else 'reserve_next'


def register_slip(db, data):
    slip = journal.identifier(data.get('slip'), 'slip')
    household = journal.identifier(data.get('household'), 'household')
    region = region_of(data)
    phrase = data.get('material')
    observed = semantics.attributes(data.get('conditions', []), 'conditions')
    kind = composition(data.get('composition'))
    departing = boolean(data.get('departing'), 'departing', False)
    claim_today = boolean(data.get('claim_today'), 'claim_today', True)
    case_id = data.get('case')
    if case_id is not None:
        case_id = journal.identifier(case_id, 'case')
        decisions.load(db, {'case': case_id})
    material = ' '.join(semantics.lexeme(phrase))
    old = db.execute('SELECT * FROM disposal_slip WHERE slip=?', (slip,)).fetchone()
    if old is not None:
        if (old['household'], old['region'], old['material'], old['composition'],
                bool(old['departing']), bool(old['claim_today']), json.loads(old['conditions']),
                old['case_id']) != (
                household, region, material, kind, departing, claim_today, observed, case_id):
            raise ServiceError(409, 'slip_reused', 'Slip identifier is already bound to another household or composition')
        return slip_view(db, old)
    # A slip is only ticketed when the live consultation accepts the load.  An
    # empty release (version 0) has no rule to contradict, so it is admitted.
    consulted = decisions.live_search(db, {'material': phrase, 'region': region,
                                            'conditions': observed})
    if consulted['version'] > 0 and consulted['outcome'] not in (
            semantics.CONFIRMED, 'collection_manual_review'):
        raise ServiceError(409, 'slip_not_accepted',
                           'Only an accepted disposal consultation can be ticketed')
    order = db.execute('SELECT COALESCE(MAX(register_order),0)+1 FROM disposal_slip WHERE region=?',
                       (region,)).fetchone()[0]
    db.execute('''INSERT INTO disposal_slip(slip,household,region,material,conditions,composition,
        departing,claim_today,register_order,status,case_id) VALUES(?,?,?,?,?,?,?,?,?,'open',?)''',
               (slip, household, region, material, json.dumps(observed), kind, int(departing),
                int(claim_today), order, case_id))
    return slip_view(db, slip_row(db, slip), created=True)


def issue_ticket(db, data):
    ticket = journal.identifier(data.get('ticket'), 'ticket')
    slip = journal.identifier(data.get('slip'), 'slip')
    prefer = data.get('policy')
    if prefer is not None and prefer not in POLICIES:
        raise ValueError('policy must be guarantee_first or reserve_next')
    returns = data.get('returns')
    if not isinstance(returns, list) or not 1 <= len(returns) <= len(PIECES):
        raise ValueError('returns must list 1–2 returned pieces')
    if any(not isinstance(kind, str) or kind not in PIECES for kind in returns):
        raise ValueError('returns must name whole, can or lid')
    row = slip_row(db, slip)
    # Re-issuing the same ticket is a pure read: it must not re-check pieces,
    # because the first issue already marked those pieces as returned.
    old = db.execute('SELECT * FROM refund_ticket WHERE ticket=?', (ticket,)).fetchone()
    if old is not None:
        if (old['slip'], tuple(ticket_kinds(db, ticket))) != (slip, tuple(returns)):
            raise ServiceError(409, 'ticket_reused', 'Ticket identifier is already bound to other returned pieces')
        return ticket_view(db, old)
    expected = expected_kinds(row)
    already = returned_kinds(db, slip)
    remaining = expected[len(already):]
    # A whole slip returns its single piece; a split slip must hand in the
    # can first, and the lid may follow in a later ticket.  A piece already
    # redeemed is not among the remaining pieces, so it can never be repaid.
    if tuple(returns) != remaining[:len(returns)]:
        raise ServiceError(409, 'reassembly_impossible',
                           'Only the next pieces that still assemble the original slip can be redeemed')
    entitlement = DEPOSIT_PER_PIECE * len(returns)
    balance, reserved, available = station_state(db, row['region'])
    policy = choose_policy(row, prefer)
    free = available
    # Keep one piece's worth for a household that must still collect today.
    # A departing household is only asked to hold back when an earlier
    # household that also must collect today has not ticketed yet; the
    # registered queue head keeps priority over a later household.
    if policy == 'reserve_next' and later_slip_unreserved(db, row):
        free = max(0, free - DEPOSIT_PER_PIECE)
    elif policy == 'guarantee_first' and earlier_slip_unreserved(db, row):
        free = max(0, free - DEPOSIT_PER_PIECE)
    payable = min(entitlement, free)
    order = db.execute('SELECT COALESCE(MAX(created_order),0)+1 FROM refund_ticket WHERE region=?',
                       (row['region'],)).fetchone()[0]
    db.execute('''INSERT INTO refund_ticket(ticket,slip,region,household,entitlement,payable_today,owed,
        policy,created_order) VALUES(?,?,?,?,?,?,?,?,?)''',
               (ticket, slip, row['region'], row['household'], entitlement, payable,
                entitlement - payable, policy, order))
    db.executemany('INSERT INTO ticket_piece(ticket,slip,position,kind) VALUES(?,?,?,?)',
                   [(ticket, slip, len(already) + index, kind) for index, kind in enumerate(returns)])
    if len(already) + len(returns) == len(expected):
        db.execute("UPDATE disposal_slip SET status='complete' WHERE slip=?", (slip,))
    return ticket_view(db, ticket_row(db, ticket), created=True)


def applied(db, ticket, stage):
    return db.execute('SELECT amount FROM deposit_payment WHERE ticket=? AND stage=?',
                      (ticket, stage)).fetchone() is not None


def claim(db, data):
    ticket = journal.identifier(data.get('ticket'), 'ticket')
    row = ticket_row(db, ticket)
    balance, reserved, available = station_state(db, row['region'])
    if applied(db, ticket, 'claim'):
        return {'ticket': ticket, 'paid': 0, 'payable_today': row['payable_today'], 'owed': row['owed'],
                'already_claimed': True, 'station_balance': balance, 'station_available': available}
    if row['payable_today'] > balance:
        raise ServiceError(409, 'station_float_insufficient', 'The station cannot honour this same-day amount')
    ensure_station(db, row['region'])
    db.execute("INSERT INTO deposit_payment(ticket,stage,amount) VALUES(?, 'claim', ?)",
               (ticket, row['payable_today']))
    db.execute('UPDATE refund_ticket SET claimed=1 WHERE ticket=?', (ticket,))
    db.execute('UPDATE station_float SET balance=balance-?,updated_at=CURRENT_TIMESTAMP WHERE region=?',
               (row['payable_today'], row['region']))
    balance, reserved, available = station_state(db, row['region'])
    return {'ticket': ticket, 'paid': row['payable_today'], 'payable_today': row['payable_today'],
            'owed': row['owed'], 'already_claimed': False, 'station_balance': balance,
            'station_available': available}


def top_up(db, data):
    topup = journal.identifier(data.get('topup'), 'topup')
    region = region_of(data)
    amount = journal.integer(data.get('amount'), 1, journal.MAX_SEQUENCE, 'amount')
    old = db.execute('SELECT region,amount FROM station_topup WHERE topup=?', (topup,)).fetchone()
    if old is not None:
        if (old['region'], old['amount']) != (region, amount):
            raise ServiceError(409, 'topup_reused', 'Top-up identifier is already bound to another amount')
        balance, _, _ = station_state(db, region)
        return {'topup': topup, 'region': region, 'amount': amount,
                'station_balance': balance, 'created': False}
    ensure_station(db, region)
    db.execute('INSERT INTO station_topup(topup,region,amount) VALUES(?,?,?)', (topup, region, amount))
    db.execute('UPDATE station_float SET balance=balance+?,updated_at=CURRENT_TIMESTAMP WHERE region=?',
               (amount, region))
    balance, _, _ = station_state(db, region)
    return {'topup': topup, 'region': region, 'amount': amount,
            'station_balance': balance, 'created': True}


def settle(db, data):
    ticket = journal.identifier(data.get('ticket'), 'ticket')
    row = ticket_row(db, ticket)
    balance, reserved, available = station_state(db, row['region'], exclude_ticket=ticket)
    if applied(db, ticket, 'settle'):
        return {'ticket': ticket, 'paid': 0, 'owed_remaining': 0, 'settled': True,
                'already_settled': True, 'station_balance': balance, 'station_available': available}
    if row['owed'] == 0:
        db.execute("INSERT INTO deposit_payment(ticket,stage,amount) VALUES(?, 'settle', 0)", (ticket,))
        db.execute('UPDATE refund_ticket SET settled=1 WHERE ticket=?', (ticket,))
        return {'ticket': ticket, 'paid': 0, 'owed_remaining': 0, 'settled': True,
                'already_settled': False, 'station_balance': balance, 'station_available': available}
    if available < row['owed']:
        raise ServiceError(409, 'station_float_insufficient', 'Top up the station before paying the owed amount')
    ensure_station(db, row['region'])
    db.execute("INSERT INTO deposit_payment(ticket,stage,amount) VALUES(?, 'settle', ?)",
               (ticket, row['owed']))
    db.execute('UPDATE refund_ticket SET settled=1 WHERE ticket=?', (ticket,))
    db.execute('UPDATE station_float SET balance=balance-?,updated_at=CURRENT_TIMESTAMP WHERE region=?',
               (row['owed'], row['region']))
    balance, reserved, available = station_state(db, row['region'])
    return {'ticket': ticket, 'paid': row['owed'], 'owed_remaining': 0, 'settled': True,
            'already_settled': False, 'station_balance': balance, 'station_available': available}


def read_station(db, data):
    region = region_of(data)
    balance, reserved, available = station_state(db, region)
    owed = db.execute('SELECT COALESCE(SUM(owed),0) FROM refund_ticket WHERE region=? AND settled=0',
                      (region,)).fetchone()[0]
    open_slips = db.execute("SELECT COUNT(*) FROM disposal_slip WHERE region=? AND status='open'",
                            (region,)).fetchone()[0]
    return {'region': region, 'balance': balance, 'reserved': reserved, 'available': available,
            'owed_total': owed, 'open_slips': open_slips}


def show_slip(db, data):
    return slip_view(db, slip_row(db, journal.identifier(data.get('slip'), 'slip')))


def show_ticket(db, data):
    return ticket_view(db, ticket_row(db, journal.identifier(data.get('ticket'), 'ticket')))


def next_slip(db, data):
    region = region_of(data)
    row = db.execute("SELECT * FROM disposal_slip WHERE region=? AND status='open' ORDER BY register_order LIMIT 1",
                     (region,)).fetchone()
    if row is None:
        return {'region': region, 'slip': None, 'next': None}
    return {'region': region, 'slip': row['slip'], 'next': slip_view(db, row)}


def browse_tickets(db, data):
    region = data.get('region')
    region = region_of(data) if region is not None else None
    slip = data.get('slip')
    if slip is not None:
        journal.identifier(slip, 'slip')
    after = journal.integer(data.get('after', 0), 0, journal.MAX_SEQUENCE, 'after')
    limit = journal.integer(data.get('limit', 25), 1, 100, 'limit')
    rows = db.execute('''SELECT * FROM refund_ticket WHERE created_order>?
        AND (? IS NULL OR region=?) AND (? IS NULL OR slip=?)
        ORDER BY created_order LIMIT ?''', (after, region, region, slip, slip, limit + 1)).fetchall()
    return {'tickets': [ticket_view(db, row) for row in rows[:limit]],
            'next_after': rows[limit - 1]['created_order'] if len(rows) > limit else None}
