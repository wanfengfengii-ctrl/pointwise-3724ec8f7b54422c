import json
from dataclasses import dataclass
from http.client import HTTPException

from proof.cueplan import affected_starts, parse_window
from proof.issues import find_dual_proof
from screening_runtime import (
    ApiError, conflict, fields, identifier, json_text, missing, request_json,
)


SCHEMA = '''
CREATE TABLE IF NOT EXISTS cue_requests (
    show_id TEXT NOT NULL,
    cue_id TEXT NOT NULL,
    film_span TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('granted', 'pending', 'rejected')),
    affected_starts TEXT NOT NULL,
    blocking_receipt TEXT,
    PRIMARY KEY (show_id, cue_id)
);
'''


def _unavailable(message):
    return ApiError(503, 'source_unavailable', message)


@dataclass(frozen=True)
class CueResult:
    show_id: str
    cue_id: str
    film_span: tuple[str, str]
    status: str
    affected_starts: tuple[int, ...]
    blocking_receipt: dict | None

    def as_dict(self):
        return {
            'show_id': self.show_id,
            'cue_id': self.cue_id,
            'film_span': list(self.film_span),
            'status': self.status,
            'affected_starts': list(self.affected_starts),
            'blocking_receipt': self.blocking_receipt,
        }


def _encode_row(row):
    return {
        'show_id': row['show_id'],
        'cue_id': row['cue_id'],
        'film_span': json.loads(row['film_span']),
        'status': row['status'],
        'affected_starts': json.loads(row['affected_starts']),
        'blocking_receipt': None if row['blocking_receipt'] is None else json.loads(row['blocking_receipt']),
    }


def _read_snapshot(seat_origin, show_id, edition_id):
    if seat_origin is None:
        raise _unavailable('playback seat is not configured')
    try:
        status, data = request_json(seat_origin, '/show_snapshot', {'show_id': show_id})
    except (OSError, HTTPException) as error:
        raise _unavailable('playback seat could not be reached') from error
    if status >= 500:
        raise _unavailable('playback seat could not provide its snapshot')
    if status != 200:
        raise _unavailable('playback seat refused the requested show snapshot')
    if not isinstance(data, dict) or data.get('complete') is not True:
        raise _unavailable('playback seat returned an incomplete snapshot')
    if (data.get('show_id'), data.get('edition_id')) != (show_id, edition_id):
        raise _unavailable('playback snapshot scope does not match the screening')
    return data


def _seat_receipts(snapshot, proof_id):
    receipts = {}
    for receipt in snapshot.get('receipts', []):
        if receipt.get('proof_id') == proof_id:
            receipts[receipt['local_beat']] = receipt
    return receipts


def _seat_disabled(snapshot, proof_id):
    return {
        entry['local_beat'] for entry in snapshot.get('disabled_starts', [])
        if entry.get('proof_id') == proof_id
    }


def _try_disable(seat_origin, show_id, edition_id, proof_id, starts):
    """Ask the seat to surrender first sound at these starts; None if it cannot answer."""
    if seat_origin is None:
        return None
    try:
        status, data = request_json(
            seat_origin, '/arbitrate_cue',
            {'show_id': show_id, 'edition_id': edition_id, 'proof_id': proof_id, 'starts': list(starts)},
        )
    except (OSError, HTTPException):
        return None
    if status != 200 or not isinstance(data, dict):
        return None
    return data


def _result(proof, cue_id, window, status, affected, blocking=None):
    return CueResult(
        proof.show_id, cue_id, (str(window[0]), str(window[1])), status, tuple(affected), blocking,
    )


def _assess(seat_origin, snapshot, proof, cue_id, window, affected):
    proof_id = proof.proof_id
    affected_set = set(affected)

    if snapshot is not None:
        receipts = _seat_receipts(snapshot, proof_id)
        heard_affected = sorted(affected_set & receipts.keys())
        if heard_affected:
            first = heard_affected[0]
            return _result(proof, cue_id, window, 'rejected', affected,
                           {'proof_id': proof_id, 'sequence': receipts[first]['sequence']})

    if not affected:
        return _result(proof, cue_id, window, 'granted', ())

    if snapshot is not None:
        receipts = _seat_receipts(snapshot, proof_id)
        if any(start in receipts for start in proof.starts if start not in affected_set):
            return _result(proof, cue_id, window, 'granted', affected)

        reply = _try_disable(seat_origin, proof.show_id, proof.edition_id, proof_id, affected)
        if reply is not None:
            if reply.get('status') == 'disabled':
                return _result(proof, cue_id, window, 'granted', affected)
            receipt = reply.get('receipt') or {}
            start = receipt.get('local_beat')
            if reply.get('status') == 'played' and start is not None:
                if start in affected_set:
                    return _result(proof, cue_id, window, 'rejected', affected,
                                   {'proof_id': proof_id, 'sequence': receipt['sequence']})
                return _result(proof, cue_id, window, 'granted', affected)
            raise _unavailable('playback seat did not confirm the arbitration')

        if _seat_disabled(snapshot, proof_id) >= affected_set:
            return _result(proof, cue_id, window, 'granted', affected)

    return _result(proof, cue_id, window, 'pending', affected)


def _read_existing(connection, show_id, cue_id, window_key):
    existing = connection.execute(
        'SELECT * FROM cue_requests WHERE show_id = ? AND cue_id = ?', (show_id, cue_id)
    ).fetchone()
    if existing is not None:
        if existing['film_span'] != window_key:
            raise conflict('cue_id is already used for a different film_span')
        if existing['status'] != 'pending':
            return _encode_row(existing)
    other = connection.execute(
        'SELECT 1 FROM cue_requests WHERE show_id = ? AND cue_id != ?', (show_id, cue_id)
    ).fetchone()
    if other is not None:
        raise conflict('this show already used its one formal cue application')
    return None


def _save(connection, result):
    connection.execute(
        '''INSERT INTO cue_requests(show_id, cue_id, film_span, status, affected_starts, blocking_receipt)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(show_id, cue_id) DO UPDATE SET
             film_span = excluded.film_span,
             status = excluded.status,
             affected_starts = excluded.affected_starts,
             blocking_receipt = excluded.blocking_receipt''',
        (result.show_id, result.cue_id, json_text(list(result.film_span)), result.status,
         json_text(list(result.affected_starts)),
         None if result.blocking_receipt is None else json_text(result.blocking_receipt)),
    )


def request_cue(database, seat_origin, data):
    fields(data, 'show_id', 'cue_id', 'film_span')
    show_id = identifier(data['show_id'], 'show_id')
    cue_id = identifier(data['cue_id'], 'cue_id')

    with database.transaction() as connection:
        proof = find_dual_proof(connection, show_id)
        if proof is None:
            raise missing('dual-start proof for this show')
        window = parse_window(data['film_span'], proof)
    window_key = json_text([str(window[0]), str(window[1])])
    affected = tuple(affected_starts(proof, window))

    with database.transaction() as connection:
        stored = _read_existing(connection, show_id, cue_id, window_key)
    if stored is not None:
        return stored

    try:
        snapshot = _read_snapshot(seat_origin, show_id, proof.edition_id)
    except ApiError:
        snapshot = None
    result = _assess(seat_origin, snapshot, proof, cue_id, window, affected)

    with database.transaction(write=True) as connection:
        again = connection.execute(
            'SELECT * FROM cue_requests WHERE show_id = ? AND cue_id = ?', (show_id, cue_id)
        ).fetchone()
        if again is not None and again['film_span'] != window_key:
            raise conflict('cue_id is already used for a different film_span')
        if again is not None and again['status'] != 'pending':
            return _encode_row(again)
        _save(connection, result)
    return result.as_dict()


def get_cue(connection, data):
    fields(data, 'show_id', 'cue_id')
    show_id = identifier(data['show_id'], 'show_id')
    cue_id = identifier(data['cue_id'], 'cue_id')
    row = connection.execute(
        'SELECT * FROM cue_requests WHERE show_id = ? AND cue_id = ?', (show_id, cue_id)
    ).fetchone()
    if row is None:
        raise missing('cue request')
    return _encode_row(row)
