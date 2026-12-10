"""Wire publication, operator review and online evidence retrieval."""
from . import decisions, deposits, journal, postings, semantics, withdrawals


def configure(db):
    journal.setup(db)
    postings.setup(db)
    withdrawals.setup(db)
    decisions.setup(db)
    deposits.setup(db)


def publish(db, data):
    return journal.activate(db, data, postings.materialize)


def restore(db, data):
    return journal.activate(db, data, postings.materialize, restore=True)


ACTIONS = {
    'stage-collection-vocabulary': journal.stage,
    'publish-collection-vocabulary': publish,
    'restore-collection-vocabulary': restore,
    'find-disposal-container': decisions.live_search,
    'capture-disposal-question': decisions.capture,
    'compare-collection-districts': semantics.cross_district,
    'preview-material-evidence': semantics.counter_examples,
    'show-source-rejections': journal.rejection_report,
    'publication-history': journal.history,
    'browse-publication': postings.records,
    'compare-publications': postings.difference,
    'list-search-keys': postings.key_inventory,
    'flag-evidence': withdrawals.flag,
    'clear-evidence': withdrawals.clear,
    'list-withdrawals': withdrawals.changes,
    'replay-observation': decisions.replay,
    'review-observation': decisions.review,
    'observation-timeline': decisions.timeline,
    'observation-review-queue': decisions.review_queue,
    'preview-withdrawal-impact': withdrawals.impact,
    'explain-retrieval': postings.explain_retrieval,
    'register-disposal-slip': deposits.register_slip,
    'issue-deposit-ticket': deposits.issue_ticket,
    'claim-deposit-ticket': deposits.claim,
    'top-up-station-float': deposits.top_up,
    'settle-deposit-ticket': deposits.settle,
    'read-station-float': deposits.read_station,
    'show-disposal-slip': deposits.show_slip,
    'show-deposit-ticket': deposits.show_ticket,
    'next-disposal-slip': deposits.next_slip,
    'browse-deposit-tickets': deposits.browse_tickets,
}

REPLAY_ACTIONS = {
    'register-disposal-slip', 'issue-deposit-ticket', 'claim-deposit-ticket',
    'top-up-station-float', 'settle-deposit-ticket',
}
