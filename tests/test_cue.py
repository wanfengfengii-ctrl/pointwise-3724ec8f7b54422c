from http.client import RemoteDisconnected

from cue_lab import relayed_pair, require_ok
from screening_runtime import request_json
from tests import SHOW, LivePair, ShowTest, film, script


DUAL_FILM = film(total_beats=30, dialogue=[[0, 8], [26, 30]])
CANDIDATES = [{'a': 1, 'b': 0}, {'a': 1, 'b': 4}]


def dual(proof_id='P', **changes):
    return {
        'proof_id': proof_id, 'show_id': SHOW, 'segment_id': 'lantern', 'revision_id': 'r1',
        'candidates': CANDIDATES, 'starts': [8, 18], **changes,
    }


def cue(cue_id='H', span=(12, 13), **changes):
    return {'show_id': SHOW, 'cue_id': cue_id, 'film_span': list(span), **changes}


class DualMixin:
    def prepare(self, pair, *, accept=True, proof=None):
        self.ok(pair.desk('put_film', DUAL_FILM))
        self.ok(pair.desk('put_script', script()))
        if proof is None:
            proof = self.ok(pair.desk('issue_dual_proof', dual()))
        if accept:
            self.ok(pair.seat('accept_proof', {'proof': proof}))
        return proof


class TestDualIssue(DualMixin, ShowTest):
    def test_version_two_round_trip(self):
        with LivePair(seed=False) as pair:
            proof = self.prepare(pair)
            self.assertEqual(proof['version'], 2)
            self.assertEqual(proof['starts'], [8, 18])
            self.assertEqual(proof['gaps'], [[8, 26]])
            self.assertEqual(self.ok(pair.desk('get_proof', {'proof_id': 'P'})), proof)

    def test_same_identity_replays_and_other_slip_conflicts(self):
        with LivePair(seed=False) as pair:
            proof = self.prepare(pair)
            self.assertEqual(self.ok(pair.desk('issue_dual_proof', dual())), proof)
            self.assertEqual(self.ok(pair.desk('issue_dual_proof', dual(starts=[18, 8]))), proof)
            self.error(pair.desk('issue_dual_proof', dual('Q')), 409, 'identity_conflict')
            self.error(pair.desk('issue_dual_proof', dual('P', starts=[9, 19])), 409, 'identity_conflict')

    def test_only_one_proof_type_per_show(self):
        with LivePair(seed=False) as pair:
            self.prepare(pair)
            self.error(pair.desk('issue_proof', {
                'proof_id': 'plain', 'show_id': SHOW, 'segment_id': 'lantern', 'revision_id': 'r1',
                'candidates': [{'a': 1, 'b': 4}],
            }), 409, 'identity_conflict')
        with LivePair(seed=False) as pair:
            self.ok(pair.desk('put_film', DUAL_FILM))
            self.ok(pair.desk('put_script', script()))
            self.ok(pair.desk('issue_proof', {
                'proof_id': 'plain', 'show_id': SHOW, 'segment_id': 'lantern', 'revision_id': 'r1',
                'candidates': [{'a': 1, 'b': 4}],
            }))
            self.error(pair.desk('issue_dual_proof', dual()), 409, 'identity_conflict')

    def test_each_start_needs_one_gap_for_all_relations(self):
        with LivePair(seed=False) as pair:
            # Gaps [8,12) and [20,30). Start 8 puts t+4 at [12,14), outside [8,12);
            # start 20 keeps both readings ([20,22) and [24,26)) inside [20,30).
            self.ok(pair.desk('put_film', film(total_beats=30, dialogue=[[0, 8], [12, 20]])))
            self.ok(pair.desk('put_script', script()))
            self.error(pair.desk('issue_dual_proof', dual(starts=[8, 20])), 400, 'invalid_input')
            proof = self.ok(pair.desk('issue_dual_proof', dual(starts=[20, 22])))
            self.assertEqual(proof['starts'], [20, 22])

    def test_invalid_starts(self):
        with LivePair(seed=False) as pair:
            self.ok(pair.desk('put_film', DUAL_FILM))
            self.ok(pair.desk('put_script', script()))
            for starts in ([8, 8], [8], [8, 18, 20], [8, '18'], [True, 18]):
                with self.subTest(starts=starts):
                    self.error(pair.desk('issue_dual_proof', dual(starts=starts)), 400, 'invalid_input')


class TestDualPlayback(DualMixin, ShowTest):
    def test_free_start_plays_and_single_receipt(self):
        with LivePair(seed=False) as pair:
            self.prepare(pair)
            played = self.ok(pair.play('P', 18))
            self.assertEqual(played['status'], 'played')
            self.assertEqual(played['receipt']['sequence'], 1)
            self.assertEqual(self.ok(pair.play('P', 8)), played)
            self.assertEqual(self.ok(pair.play('P', 18)), played)
            self.assertEqual(len(self.ok(pair.snapshot())['receipts']), 1)

    def test_unlisted_start_is_input_error(self):
        with LivePair(seed=False) as pair:
            self.prepare(pair)
            self.error(pair.play('P', 10), 400, 'invalid_input')
            self.error(pair.play('P', 9), 400, 'invalid_input')

    def test_reopening_seat_keeps_single_receipt(self):
        with LivePair(seed=False) as pair:
            proof = self.prepare(pair)
            played = self.ok(pair.play('P', 18))
            pair.restart_seat()
            self.ok(pair.seat('accept_proof', {'proof': proof}))
            self.assertEqual(self.ok(pair.play('P', 8)), played)


class TestCue(DualMixin, ShowTest):
    def test_unaffected_window_grants_offline(self):
        with LivePair(seed=False) as pair:
            proof = self.prepare(pair, accept=False)
            pair.stop_seat()
            response = self.ok(pair.desk('request_cue', cue(span=(10, 12))))
            self.assertEqual(response['status'], 'granted')
            self.assertEqual(response['affected_starts'], [])
            self.assertIsNone(response['blocking_receipt'])
            self.assertEqual(response['film_span'], ['10', '12'])
            self.assertEqual(self.ok(pair.desk('get_cue', {'show_id': SHOW, 'cue_id': 'H'})), response)
            pair.start_seat()
            self.ok(pair.seat('accept_proof', {'proof': proof}))
            self.assertEqual(self.ok(pair.snapshot())['disabled_starts'], [])
            self.assertEqual(self.ok(pair.play('P', 8))['status'], 'played')

    def test_fresh_window_grants_by_disabling_affected_start(self):
        with LivePair(seed=False) as pair:
            self.prepare(pair)
            response = self.ok(pair.desk('request_cue', cue()))
            self.assertEqual(response['status'], 'granted')
            self.assertEqual(response['affected_starts'], [8])
            disabled = self.ok(pair.play('P', 8))
            self.assertEqual(disabled, {'status': 'disabled', 'proof_id': 'P', 'local_beat': 8})
            played = self.ok(pair.play('P', 18))
            self.assertEqual(played['status'], 'played')
            self.assertEqual(self.ok(pair.play('P', 8)), played)

    def test_played_affected_start_rejects_with_receipt(self):
        with LivePair(seed=False) as pair:
            self.prepare(pair)
            played = self.ok(pair.play('P', 8))
            response = self.ok(pair.desk('request_cue', cue()))
            self.assertEqual(response['status'], 'rejected')
            self.assertEqual(response['affected_starts'], [8])
            self.assertEqual(response['blocking_receipt'], {'proof_id': 'P', 'sequence': played['receipt']['sequence']})

    def test_free_start_play_allows_later_cue(self):
        with LivePair(seed=False) as pair:
            self.prepare(pair)
            played = self.ok(pair.play('P', 18))
            response = self.ok(pair.desk('request_cue', cue()))
            self.assertEqual(response['status'], 'granted')
            self.assertEqual(response['affected_starts'], [8])
            self.assertIsNone(response['blocking_receipt'])
            self.assertEqual(self.ok(pair.play('P', 8)), played)

    def test_pending_when_request_never_reaches_seat(self):
        with relayed_pair() as pair:
            self.prepare(pair)
            pair.relay.arm('/arbitrate_cue', 'before')
            pending = self.ok(pair.desk('request_cue', cue()))
            self.assertEqual(pending['status'], 'pending')
            self.assertEqual(pending['affected_starts'], [8])
            self.assertEqual(self.ok(pair.play('P', 8))['status'], 'played')
            retried = self.ok(pair.desk('request_cue', cue()))
            self.assertEqual(retried['status'], 'rejected')

    def test_pending_when_seat_disabled_but_reply_lost(self):
        with relayed_pair() as pair:
            self.prepare(pair)
            pair.relay.arm('/arbitrate_cue', 'after')
            try:
                request_json(pair.desk_url, '/request_cue', cue())
            except RemoteDisconnected:
                pass
            self.assertEqual(self.ok(pair.desk('get_cue', {'show_id': SHOW, 'cue_id': 'H'}))['status'], 'pending')
            self.assertEqual(self.ok(pair.play('P', 8))['status'], 'disabled')
            pair.stop_desk()
            pair.start_desk()
            retried = self.ok(pair.desk('request_cue', cue()))
            self.assertEqual(retried['status'], 'granted')
            self.assertEqual(self.ok(pair.play('P', 8))['status'], 'disabled')
            self.assertEqual(self.ok(pair.play('P', 18))['status'], 'played')
            self.assertEqual(self.ok(pair.desk('get_cue', {'show_id': SHOW, 'cue_id': 'H'}))['status'], 'granted')

    def test_one_application_per_show_and_cue_identity(self):
        with LivePair(seed=False) as pair:
            self.prepare(pair)
            first = self.ok(pair.desk('request_cue', cue()))
            self.assertEqual(self.ok(pair.desk('request_cue', cue())), first)
            self.error(pair.desk('request_cue', cue(span=(13, 14))), 409, 'identity_conflict')
            self.error(pair.desk('request_cue', cue(cue_id='I', span=(10, 12))), 409, 'identity_conflict')

    def test_window_validation(self):
        with LivePair(seed=False) as pair:
            self.prepare(pair)
            for span in ([13, 12], [13, 13], [26, 28], [7, 9], [8], ['x', 9]):
                with self.subTest(span=span):
                    self.error(pair.desk('request_cue', cue(span=span)), 400, 'invalid_input')
            self.error(pair.desk('get_cue', {'show_id': SHOW, 'cue_id': 'H'}), 404, 'not_found')

    def test_cue_needs_a_dual_proof(self):
        with LivePair(seed=False) as pair:
            self.ok(pair.desk('put_film', DUAL_FILM))
            self.ok(pair.desk('put_script', script()))
            self.error(pair.desk('request_cue', cue()), 404, 'not_found')

    def test_late_install_does_not_restore_disabled_start(self):
        with LivePair(seed=False) as pair:
            proof = self.prepare(pair, accept=False)
            self.assertEqual(self.ok(pair.desk('request_cue', cue()))['status'], 'granted')
            self.ok(pair.seat('accept_proof', {'proof': proof}))
            self.assertEqual(self.ok(pair.play('P', 8))['status'], 'disabled')
            pair.restart_seat()
            self.ok(pair.seat('accept_proof', {'proof': proof}))
            self.assertEqual(self.ok(pair.play('P', 8))['status'], 'disabled')
            self.assertEqual(self.ok(pair.play('P', 18))['status'], 'played')

    def test_close_records_actual_origin_after_cue(self):
        with LivePair(seed=False) as pair:
            proof = self.prepare(pair)
            self.assertEqual(self.ok(pair.desk('request_cue', cue()))['status'], 'granted')
            self.assertEqual(self.ok(pair.play('P', 8))['status'], 'disabled')
            played = self.ok(pair.play('P', 18))
            book = self.ok(pair.close_book('cue-book'))
            self.assertEqual(book['played'], [{'receipt': played['receipt'], 'origin': proof}])
            self.assertEqual(book['unplayed'], [])
