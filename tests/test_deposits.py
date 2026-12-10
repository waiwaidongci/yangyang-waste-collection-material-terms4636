import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from service.application import Application
from service.domain import deposits, semantics, workflow
from service.errors import ServiceError


def configure_app(path):
    return Application(path, workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)


class DepositTicketTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'deposits.sqlite3'
        self.app = configure_app(self.path)

    def dispatch(self, action, data, key=None):
        return self.app.dispatch(action, data, key)[0]

    def slip(self, slip, household, composition='split', **options):
        return self.dispatch('register-disposal-slip', {
            'slip': slip, 'household': household, 'region': 'east-quay',
            'material': 'tin lid', 'composition': composition, **options,
        })

    def ticket(self, ticket, slip, returns, **options):
        return self.dispatch('issue-deposit-ticket', {
            'ticket': ticket, 'slip': slip, 'returns': returns, **options,
        })

    def station(self):
        return self.dispatch('read-station-float', {'region': 'east-quay'})


class TicketIssuingTests(DepositTicketTests):
    def test_departing_household_is_guaranteed_full_same_day_redemption(self):
        self.slip('s1', 'h1', departing=True)
        issued = self.ticket('t1', 's1', ['can'])
        self.assertEqual((issued['entitlement'], issued['payable_today'], issued['owed']), (2, 2, 0))
        self.assertEqual(issued['policy'], 'guarantee_first')
        self.assertTrue(issued['created'])
        self.assertEqual(issued['station_balance'], 2)
        self.assertEqual(issued['station_available'], 0)

    def test_ticket_states_what_can_be_collected_today_and_station_remainder(self):
        self.slip('s1', 'h1', departing=True)
        self.slip('s2', 'h2')
        first = self.ticket('t1', 's1', ['can'])
        self.dispatch('claim-deposit-ticket', {'ticket': 't1'})
        second = self.ticket('t2', 's2', ['can'])
        self.assertEqual(second['payable_today'], 0)
        self.assertEqual(second['owed'], 2)
        self.assertEqual(second['policy'], 'reserve_next')
        self.assertEqual(second['station_balance'], 0)
        self.assertEqual(second['station_available'], 0)
        self.assertLessEqual(second['payable_today'], second['station_balance'])
        self.assertEqual(second['entitlement'], second['payable_today'] + second['owed'])

    def test_next_household_can_read_back_the_remaining_station_float(self):
        self.slip('s1', 'h1', departing=True)
        issued = self.ticket('t1', 's1', ['can'])
        self.assertEqual(issued['station_available'], 0)
        self.assertEqual(self.station()['available'], 0)
        self.dispatch('claim-deposit-ticket', {'ticket': 't1'})
        self.assertEqual(self.station()['balance'], 0)

    def test_reserve_next_keeps_one_piece_for_a_later_same_day_household(self):
        # The two-yuan float cannot pay two households today, so the first
        # ticket keeps one piece's worth back for the next household.
        self.slip('s1', 'h1')
        self.slip('s2', 'h2')
        issued = self.ticket('t1', 's1', ['can'])
        self.assertEqual((issued['payable_today'], issued['owed']), (0, 2))
        self.assertEqual(issued['policy'], 'reserve_next')
        self.assertEqual(issued['station_available'], 2)
        self.assertEqual(issued['station_balance'], 2)
        # The next household can still collect its two yuan the same day.
        following = self.ticket('t2', 's2', ['can'])
        self.assertEqual((following['payable_today'], following['owed']), (2, 0))
        self.assertEqual(following['same_day_full'], True)

    def test_same_slip_identifier_bound_to_different_composition_is_rejected(self):
        self.slip('s1', 'h1')
        with self.assertRaises(ServiceError) as caught:
            self.dispatch('register-disposal-slip', {
                'slip': 's1', 'household': 'h2', 'region': 'east-quay',
                'material': 'tin lid', 'composition': 'whole'})
        self.assertEqual(caught.exception.code, 'slip_reused')

    def test_composition_must_be_whole_or_split(self):
        with self.assertRaises(ServiceError) as caught:
            self.dispatch('register-disposal-slip', {
                'slip': 's1', 'household': 'h1', 'region': 'east-quay',
                'material': 'tin lid', 'composition': 'lid-and-can'})
        self.assertEqual(caught.exception.code, 'invalid_action_input')

    def test_ticket_issue_reads_back_remaining_float_for_the_next_ticket(self):
        self.slip('s1', 'h1', departing=True)
        self.slip('s2', 'h2')
        first = self.ticket('t1', 's1', ['can'])
        self.assertEqual(first['station_available'], 0)
        rows = self.dispatch('browse-deposit-tickets', {'region': 'east-quay'})
        self.assertEqual([row['ticket'] for row in rows['tickets']], ['t1'])
        self.assertEqual(rows['tickets'][0]['station_available'], 0)
        self.assertIsNone(rows['next_after'])


class ReassemblyTests(DepositTicketTests):
    def test_split_piece_must_be_returned_can_first(self):
        self.slip('s1', 'h1', composition='split')
        with self.assertRaises(ServiceError) as caught:
            self.ticket('t1', 's1', ['lid'])
        self.assertEqual(caught.exception.code, 'reassembly_impossible')

    def test_only_pieces_that_still_assemble_the_original_slip_are_redeemed(self):
        self.slip('s1', 'h1', composition='split')
        self.ticket('t1', 's1', ['can'])
        with self.assertRaises(ServiceError) as caught:
            self.ticket('t2', 's1', ['can'])
        self.assertEqual(caught.exception.code, 'reassembly_impossible')
        second = self.ticket('t2', 's1', ['lid'])
        self.assertEqual(second['entitlement'], 2)
        self.assertEqual(self.dispatch('show-disposal-slip', {'slip': 's1'})['status'], 'complete')

    def test_whole_piece_cannot_be_redeemed_twice(self):
        self.slip('s1', 'h1', composition='whole')
        self.ticket('t1', 's1', ['whole'])
        with self.assertRaises(ServiceError) as caught:
            self.ticket('t2', 's1', ['whole'])
        self.assertEqual(caught.exception.code, 'reassembly_impossible')

    def test_pieces_of_two_different_slips_do_not_assemble_each_other(self):
        self.slip('s1', 'h1', composition='split')
        self.slip('s2', 'h2', composition='split')
        self.ticket('t1', 's1', ['can'])
        self.ticket('t2', 's2', ['can'])
        # A lid against the first slip pays 2; the second slip's can is already spent.
        with self.assertRaises(ServiceError) as caught:
            self.ticket('t3', 's2', ['can', 'lid'])
        self.assertEqual(caught.exception.code, 'reassembly_impossible')


class PaymentTests(DepositTicketTests):
    def test_claim_pays_same_day_amount_once(self):
        self.slip('s1', 'h1', composition='whole', departing=True)
        self.ticket('t1', 's1', ['whole'])
        first = self.dispatch('claim-deposit-ticket', {'ticket': 't1'})
        self.assertEqual((first['paid'], first['already_claimed']), (2, False))
        self.assertEqual(first['station_balance'], 0)
        again = self.dispatch('claim-deposit-ticket', {'ticket': 't1'})
        self.assertEqual((again['paid'], again['already_claimed']), (0, True))
        self.assertEqual(again['station_balance'], 0)

    def test_ticket_never_promises_more_than_the_float(self):
        self.slip('s1', 'h1', composition='whole', departing=True)
        issued = self.ticket('t1', 's1', ['whole'])
        self.assertLessEqual(issued['payable_today'], issued['station_balance'])
        self.assertEqual(issued['station_available'], issued['station_balance'] - issued['payable_today'])
        drawer = self.dispatch('top-up-station-float', {
            'topup': 'u1', 'region': 'east-quay', 'amount': 4})
        self.assertEqual(drawer['station_balance'], 6)
        self.dispatch('claim-deposit-ticket', {'ticket': 't1'})
        self.assertEqual(self.station()['available'], 4)

    def test_shortfall_is_paid_after_top_up_with_the_original_ticket(self):
        self.slip('s1', 'h1', departing=True)
        self.ticket('t1', 's1', ['can'])
        self.dispatch('claim-deposit-ticket', {'ticket': 't1'})
        self.slip('s2', 'h2')
        short = self.ticket('t2', 's2', ['can'])
        self.assertEqual((short['payable_today'], short['owed']), (0, 2))
        self.dispatch('claim-deposit-ticket', {'ticket': 't2'})
        with self.assertRaises(ServiceError) as caught:
            self.dispatch('settle-deposit-ticket', {'ticket': 't2'})
        self.assertEqual(caught.exception.code, 'station_float_insufficient')
        self.dispatch('top-up-station-float', {'topup': 'u1', 'region': 'east-quay', 'amount': 2})
        settled = self.dispatch('settle-deposit-ticket', {'ticket': 't2'})
        self.assertEqual((settled['paid'], settled['owed_remaining']), (2, 0))
        self.assertEqual(settled['station_balance'], 0)

    def test_settlement_retry_never_pays_twice(self):
        self.slip('s1', 'h1', departing=True)
        self.ticket('t1', 's1', ['can'])
        self.dispatch('claim-deposit-ticket', {'ticket': 't1'})
        self.slip('s2', 'h2')
        short = self.ticket('t2', 's2', ['can'])
        self.assertEqual(short['owed'], 2)
        self.dispatch('claim-deposit-ticket', {'ticket': 't2'})
        self.dispatch('top-up-station-float', {'topup': 'u1', 'region': 'east-quay', 'amount': 2})
        once = self.dispatch('settle-deposit-ticket', {'ticket': 't2'})
        twice = self.dispatch('settle-deposit-ticket', {'ticket': 't2'})
        self.assertEqual((once['paid'], once['already_settled']), (2, False))
        self.assertEqual((twice['paid'], twice['already_settled']), (0, True))
        self.assertEqual(twice['station_balance'], once['station_balance'])

    def test_replayed_request_returns_the_same_receipt_without_paying_again(self):
        self.slip('s1', 'h1', composition='whole', departing=True)
        self.ticket('t1', 's1', ['whole'])
        first, replay = self.app.dispatch('claim-deposit-ticket', {'ticket': 't1'}, 'claim-once')
        second, replayed = self.app.dispatch('claim-deposit-ticket', {'ticket': 't1'}, 'claim-once')
        self.assertEqual((first, second), (second, first))
        self.assertFalse(replay)
        self.assertTrue(replayed)
        self.assertEqual(self.station()['balance'], 0)

    def test_top_up_is_idempotent_and_cannot_be_reused_for_another_amount(self):
        first = self.dispatch('top-up-station-float', {'topup': 'u1', 'region': 'east-quay', 'amount': 2})
        self.assertEqual(first['station_balance'], 4)
        again = self.dispatch('top-up-station-float', {'topup': 'u1', 'region': 'east-quay', 'amount': 2})
        self.assertEqual((again['station_balance'], again['created']), (4, False))
        with self.assertRaises(ServiceError) as caught:
            self.dispatch('top-up-station-float', {'topup': 'u1', 'region': 'east-quay', 'amount': 3})
        self.assertEqual(caught.exception.code, 'topup_reused')

    def test_zero_owed_ticket_settles_without_moving_cash(self):
        self.slip('s1', 'h1', composition='whole', departing=True)
        self.ticket('t1', 's1', ['whole'])
        self.dispatch('claim-deposit-ticket', {'ticket': 't1'})
        zero = self.dispatch('settle-deposit-ticket', {'ticket': 't1'})
        self.assertEqual((zero['paid'], zero['settled']), (0, True))
        self.assertEqual(zero['station_balance'], 0)


class QueueAndRecordTests(DepositTicketTests):
    def test_first_registered_household_keeps_same_day_priority(self):
        self.slip('head', 'h1', departing=True)
        self.slip('next', 'h2')
        self.dispatch('top-up-station-float', {'topup': 'u0', 'region': 'east-quay', 'amount': 2})
        # The next household tickets before the head: it may not consume the
        # head's guaranteed piece.
        next_ticket = self.ticket('t-next', 'next', ['can'])
        self.assertLessEqual(next_ticket['payable_today'], deposits.INITIAL_STATION_FLOAT)
        head_ticket = self.ticket('t-head', 'head', ['can'])
        self.assertEqual(head_ticket['owed'], 0)
        self.assertEqual(head_ticket['payable_today'], 2)

    def test_next_disposal_slip_returns_the_head_of_the_queue(self):
        self.slip('s1', 'h1')
        self.slip('s2', 'h2')
        queue = self.dispatch('next-disposal-slip', {'region': 'east-quay'})
        self.assertEqual(queue['slip'], 's1')
        self.assertEqual(queue['next']['remaining'], ['can', 'lid'])
        self.ticket('t1', 's1', ['can'])
        self.ticket('t2', 's1', ['lid'])
        self.assertEqual(self.dispatch('next-disposal-slip', {'region': 'east-quay'})['slip'], 's2')

    def test_slip_replayed_stage_is_idempotent(self):
        first = self.slip('s1', 'h1')
        again = self.slip('s1', 'h1')
        self.assertEqual(again['created'], False)
        self.assertEqual(first['register_order'], 1)
        self.assertEqual((first['register_order'], again['register_order']), (1, 1))

    def test_ticket_issue_is_idempotent_for_the_same_returned_pieces(self):
        self.slip('s1', 'h1', departing=True)
        first = self.ticket('t1', 's1', ['can'])
        again = self.ticket('t1', 's1', ['can'])
        self.assertEqual((again['created'], again['payable_today']), (False, first['payable_today']))
        with self.assertRaises(ServiceError) as caught:
            self.ticket('t1', 's1', ['can', 'lid'])
        self.assertEqual(caught.exception.code, 'ticket_reused')

    def test_browse_tickets_paginates_in_issue_order(self):
        self.slip('s1', 'h1')
        self.ticket('t1', 's1', ['can'])
        self.ticket('t2', 's1', ['lid'])
        page = self.dispatch('browse-deposit-tickets', {'limit': 1})
        rest = self.dispatch('browse-deposit-tickets', {'after': page['next_after']})
        self.assertEqual([row['ticket'] for row in page['tickets'] + rest['tickets']], ['t1', 't2'])


class ConsultationRegressionTests(unittest.TestCase):
    """The east-quay consultation used to report every repeated tin rule."""
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = configure_app(Path(directory.name) / 'tins.sqlite3')
        codes = [f'tin-{index:02d}' for index in range(12)]
        entries = [{'id': code, 'region': 'east-quay', 'phrase': 'tin lid',
                    'container': 'hard-plastics', 'decision': 'accept',
                    'notice': f'East Quay tin notice {index}'} for index, code in enumerate(codes)]
        self.app.dispatch('stage-collection-vocabulary',
                          {'packet': 'tins', 'source': 'East Quay tins', 'entries': entries})
        self.app.dispatch('publish-collection-vocabulary', {'packet': 'tins', 'expected_version': 0})

    def test_only_the_head_of_identical_tin_rules_is_marked(self):
        answer = self.app.dispatch('find-disposal-container', {
            'material': 'tin lid', 'region': 'east-quay', 'conditions': []})[0]
        self.assertEqual(answer['outcome'], semantics.CONFIRMED)
        self.assertEqual(answer['match_ids'], ['tin-00'])
        self.assertEqual(len(answer['collapsed_match_ids']), 11)

    def test_consultation_stays_within_the_latency_budget(self):
        query = {'material': 'tin lid', 'region': 'east-quay', 'conditions': []}
        started = time.perf_counter()
        self.app.dispatch('find-disposal-container', query)
        self.assertLess((time.perf_counter() - started) * 1000, 200)
        self.assertLess(len(semantics.lexeme('tin lid')), 13)


class ValidationTests(DepositTicketTests):
    def test_slip_requires_an_accepted_live_consultation(self):
        packet = json.loads(Path('fixtures/east-quay-terms.json').read_text())
        self.dispatch('stage-collection-vocabulary', packet)
        self.dispatch('publish-collection-vocabulary', {'packet': packet['packet'], 'expected_version': 0})
        with self.assertRaises(ServiceError) as caught:
            self.dispatch('register-disposal-slip', {
                'slip': 's1', 'household': 'h1', 'region': 'east-quay',
                'material': 'plastic film', 'composition': 'whole'})
        self.assertEqual(caught.exception.code, 'slip_not_accepted')

    def test_region_and_composition_are_validated(self):
        for data in (
            {'slip': 'a', 'household': 'h', 'region': 'all', 'material': 'tin lid'},
            {'slip': 'b', 'household': 'h', 'region': 'west-yard', 'material': 'tin lid',
             'composition': 'split-and-whole'},
        ):
            with self.subTest(data=data), self.assertRaises(ServiceError) as caught:
                self.dispatch('register-disposal-slip', data)
            self.assertEqual(caught.exception.code, 'invalid_action_input')

    def test_material_phrase_is_limited_to_twelve_words(self):
        with self.assertRaises(ValueError) as caught:
            semantics.lexeme(' '.join(f'word{index}' for index in range(13)))
        self.assertIn('12 tokens', str(caught.exception))

    def test_unknown_slip_and_ticket_are_reported_with_a_404(self):
        with self.assertRaises(ServiceError) as caught:
            self.dispatch('show-disposal-slip', {'slip': 'missing'})
        self.assertEqual(caught.exception.code, 'slip_unknown')
        with self.assertRaises(ServiceError) as caught:
            self.dispatch('show-deposit-ticket', {'ticket': 'missing'})
        self.assertEqual(caught.exception.code, 'ticket_unknown')


if __name__ == '__main__':
    unittest.main()
