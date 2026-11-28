from pathlib import Path
from tempfile import TemporaryDirectory

from proof.desk import ProofDesk, seed_examples
from screening_runtime import json_text, request_json, running_server
from seat.service import SeatService


def _call(origin, endpoint, body):
    status, result = request_json(origin, endpoint, body)
    if status != 200:
        raise RuntimeError(f'{endpoint} returned HTTP {status}: {result}')
    return result


def _demonstrate_plain(root):
    desk_path = root / 'desk.sqlite3'
    seat_path = root / 'seat.sqlite3'
    sample = seed_examples(ProofDesk(desk_path))
    film = sample['film']
    show_id = film['show_id']
    edition_id = film['edition_id']
    proof_id = sample['proof']['proof_id']
    play_request = {'proof_id': proof_id, 'local_beat': 4}
    marker = {
        'marker_id': 'opening-slate', 'show_id': show_id, 'edition_id': edition_id,
        'local_beat': 1, 'film_beat': 5,
    }
    seat = SeatService(seat_path, show_id, edition_id)
    with running_server(seat) as seat_url:
        desk = ProofDesk(desk_path, seat_url)
        with running_server(desk) as desk_url:
            proof = _call(desk_url, '/get_proof', {'proof_id': proof_id})
            _call(seat_url, '/accept_proof', {'proof': proof})
        before = _call(seat_url, '/play', play_request)
        _call(seat_url, '/accept_marker', marker)
        after = _call(seat_url, '/play', play_request)

    reopened_seat = SeatService(seat_path, show_id, edition_id)
    with running_server(reopened_seat) as seat_url:
        replay = _call(seat_url, '/play', {'proof_id': proof_id, 'local_beat': 20})
        with running_server(ProofDesk(desk_path, seat_url)) as desk_url:
            close = _call(desk_url, '/close_show', {'show_id': show_id, 'book_id': 'evening-book'})
            archive = _call(desk_url, '/get_close', {'book_id': 'evening-book'})

    actual = {
        'before': before['status'],
        'after': after['status'],
        'film_span': after.get('receipt', {}).get('film_span'),
        'same_receipt_after_reopen': replay == after,
    }
    expected = {
        'before': 'wait', 'after': 'played', 'film_span': ['8', '10'], 'same_receipt_after_reopen': True,
    }
    downstream_actual = {
        'played_ids': [entry['receipt']['proof_id'] for entry in close['played']],
        'origins': [entry['origin']['revision_id'] for entry in close['played']],
        'unplayed_count': len(close['unplayed']),
        'same_archive': archive == close,
    }
    downstream_expected = {
        'played_ids': ['opening'], 'origins': ['r1'], 'unplayed_count': 0, 'same_archive': True,
    }
    if actual != expected or downstream_actual != downstream_expected:
        raise RuntimeError(f'unexpected playback or handover result: {actual}, {downstream_actual}')
    print('POINTWISE_SCENARIO ' + json_text({
        'case_id': 'v6.late_safe',
        'input': {'gaps': proof['gaps'], 'candidates': proof['candidates'], 'duration': proof['duration'],
                  'play': play_request, 'late_marker': marker},
        'expected': expected,
        'actual': actual,
        'downstream_expected': downstream_expected,
        'downstream_actual': downstream_actual,
        'code_paths': ['proof/dispatch.py', 'seat/eligibility.py', 'seat/playback.py', 'handover/session.py'],
        'oracle': 'At local [4,6), 2t gives [8,12) and t+4 gives [8,10). At local 1 only t+4 gives 5. One original receipt therefore belongs in the book.',
    }))


def _demonstrate_dual_cue(root):
    desk_path = root / 'dual-desk.sqlite3'
    seat_path = root / 'dual-seat.sqlite3'
    show_id = 'riverside'
    edition_id = 'riverside-cut'
    film = {'show_id': show_id, 'edition_id': edition_id, 'total_beats': 30,
            'dialogue': [[0, 8], [26, 30]]}
    script = {'segment_id': 'lantern', 'revision_id': 'r1', 'text': '一盏纸灯映在河面上。', 'duration': 2}
    dual_request = {
        'proof_id': 'P', 'show_id': show_id, 'segment_id': 'lantern', 'revision_id': 'r1',
        'candidates': [{'a': 1, 'b': 0}, {'a': 1, 'b': 4}], 'starts': [8, 18],
    }
    cue_request = {'show_id': show_id, 'cue_id': 'H', 'film_span': [12, 13]}

    seat = SeatService(seat_path, show_id, edition_id)
    with running_server(seat) as seat_url:
        desk = ProofDesk(desk_path, seat_url)
        with running_server(desk) as desk_url:
            _call(desk_url, '/put_film', film)
            _call(desk_url, '/put_script', script)
            proof = _call(desk_url, '/issue_dual_proof', dual_request)
            _call(seat_url, '/accept_proof', {'proof': proof})
            cue = _call(desk_url, '/request_cue', cue_request)
            disabled = _call(seat_url, '/play', {'proof_id': 'P', 'local_beat': 8})
            played = _call(seat_url, '/play', {'proof_id': 'P', 'local_beat': 18})

    with running_server(SeatService(seat_path, show_id, edition_id)) as seat_url:
        replay = _call(seat_url, '/play', {'proof_id': 'P', 'local_beat': 8})
        with running_server(ProofDesk(desk_path, seat_url)) as desk_url:
            read_cue = _call(desk_url, '/get_cue', {'show_id': show_id, 'cue_id': 'H'})
            close = _call(desk_url, '/close_show', {'show_id': show_id, 'book_id': 'dual-book'})

    actual = {
        'proof_version': proof['version'],
        'proof_starts': proof['starts'],
        'cue_status': cue['status'],
        'cue_span': cue['film_span'],
        'affected_starts': cue['affected_starts'],
        'cue_stable': read_cue == cue,
        'disabled_8': disabled['status'],
        'played_18': played['status'],
        'replay_8': replay['status'],
        'replay_points_to_18': replay.get('receipt', {}).get('local_beat'),
    }
    expected = {
        'proof_version': 2,
        'proof_starts': [8, 18],
        'cue_status': 'granted',
        'cue_span': ['12', '13'],
        'affected_starts': [8],
        'cue_stable': True,
        'disabled_8': 'disabled',
        'played_18': 'played',
        'replay_8': 'played',
        'replay_points_to_18': 18,
    }
    downstream_actual = {
        'played_beat': close['played'][0]['receipt']['local_beat'],
        'origin_proof': close['played'][0]['origin']['proof_id'],
        'origin_starts': close['played'][0]['origin']['starts'],
    }
    downstream_expected = {'played_beat': 18, 'origin_proof': 'P', 'origin_starts': [8, 18]}
    if actual != expected or downstream_actual != downstream_expected:
        raise RuntimeError(f'unexpected dual or cue result: {actual}, {downstream_actual}')
    print('POINTWISE_SCENARIO ' + json_text({
        'case_id': 'v6.dual_cue',
        'input': {'film': film, 'duration': 2, 'candidates': dual_request['candidates'],
                  'starts': dual_request['starts'], 'cue': cue_request},
        'expected': expected,
        'actual': actual,
        'downstream_expected': downstream_expected,
        'downstream_actual': downstream_actual,
        'code_paths': ['proof/issues.py', 'proof/cueplan.py', 'proof/cues.py',
                       'seat/arbitration.py', 'seat/playback.py', 'handover/session.py'],
        'oracle': 'Start 8 reads [8,10) under t and [12,14) under t+4, so [12,13) intersects it; the seat disables start 8. Start 18 reads [18,20) and [22,24), stays clear, and is heard once. The close book keeps that receipt and the frozen V2 origin.',
    }))


def main():
    with TemporaryDirectory(prefix='narration-demo-') as directory:
        root = Path(directory)
        _demonstrate_plain(root)
        _demonstrate_dual_cue(root)


if __name__ == '__main__':
    main()
