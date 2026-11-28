from screening_runtime import fields, identifier, integer, invalid
from seat.intake import read_seat_scope
from seat.receipts import get_first_receipt


SCHEMA = '''
CREATE TABLE IF NOT EXISTS disabled_starts (
    proof_id TEXT NOT NULL,
    local_beat INTEGER NOT NULL,
    PRIMARY KEY (proof_id, local_beat)
);
'''


def _read_starts(raw):
    if not isinstance(raw, list) or not raw:
        raise invalid('starts must be a nonempty array of local beats')
    return tuple(integer(value, 'start') for value in raw)


def is_disabled(connection, proof_id, local_beat):
    row = connection.execute(
        'SELECT 1 FROM disabled_starts WHERE proof_id = ? AND local_beat = ?',
        (proof_id, local_beat),
    ).fetchone()
    return row is not None


def arbitrate_cue(connection, data):
    """Persist the loss of first-utterance eligibility for the given starts.

    The playback seat owns actual sound, so it answers with the slip's first
    receipt when one already exists; otherwise it records the starts as
    permanently disabled and confirms.  A proof need not be accepted yet: the
    desk may apply for a cue before the frozen slip reaches the seat.
    """
    fields(data, 'show_id', 'edition_id', 'proof_id', 'starts')
    show_id = identifier(data['show_id'], 'show_id')
    edition_id = identifier(data['edition_id'], 'edition_id')
    proof_id = identifier(data['proof_id'], 'proof_id')
    starts = _read_starts(data['starts'])
    read_seat_scope(connection).require(show_id, edition_id)

    receipt = get_first_receipt(connection, proof_id)
    if receipt is not None:
        return {'status': 'played', 'receipt': receipt.as_dict()}

    for beat in starts:
        connection.execute(
            'INSERT OR IGNORE INTO disabled_starts(proof_id, local_beat) VALUES (?, ?)',
            (proof_id, beat),
        )
    return {'status': 'disabled', 'proof_id': proof_id, 'starts': list(starts)}
