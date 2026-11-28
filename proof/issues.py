import json

from proof.dispatch import decode_proof, encode_proof, freeze_envelope
from proof.gaps import covering_gap_for_start
from proof.planning import prepare_dual_proof, prepare_proof
from screening_runtime import conflict, identifier, invalid, json_text, missing


SCHEMA = '''
CREATE TABLE IF NOT EXISTS issued_proofs (
    proof_id TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS show_modes (
    show_id TEXT PRIMARY KEY,
    mode TEXT NOT NULL CHECK (mode IN ('plain', 'dual'))
);
'''


def _mode_row(connection, show_id):
    row = connection.execute('SELECT mode FROM show_modes WHERE show_id = ?', (show_id,)).fetchone()
    return None if row is None else row['mode']


def _bind_mode(connection, show_id, mode):
    current = _mode_row(connection, show_id)
    if current is None:
        connection.execute('INSERT INTO show_modes VALUES (?, ?)', (show_id, mode))
        return mode
    if current != mode:
        raise conflict('this show was first issued as a different proof type')
    return current


def _store(connection, proof):
    payload = json_text(encode_proof(proof))
    row = connection.execute(
        'SELECT payload FROM issued_proofs WHERE proof_id = ?', (proof.proof_id,)
    ).fetchone()
    if row is None:
        connection.execute('INSERT INTO issued_proofs VALUES (?, ?)', (proof.proof_id, payload))
    elif row['payload'] != payload:
        raise conflict('proof_id already identifies different frozen material')
    return proof


def _require_single_gap(proof):
    duration = proof.duration.beats
    for start in proof.starts:
        local_end = duration + start
        durations = [
            (relation.at(start), relation.at(local_end)) for relation in proof.candidates
        ]
        if covering_gap_for_start(proof.gaps, durations) is None:
            raise invalid(
                'no single permitted gap covers the full reading at start %d under every relation' % start
            )


def issue_proof(connection, data):
    draft = prepare_proof(connection, data)
    _bind_mode(connection, draft.screening.show_id, 'plain')
    return _store(connection, freeze_envelope(draft))


def issue_dual_proof(connection, data):
    draft = prepare_dual_proof(connection, data)
    proof = freeze_envelope(draft)
    _require_single_gap(proof)
    existing = find_dual_proof(connection, proof.show_id)
    if existing is not None and existing.proof_id != proof.proof_id:
        raise conflict('a dual-start show issues only its one frozen slip')
    _bind_mode(connection, proof.show_id, 'dual')
    return _store(connection, proof)


def get_proof(connection, proof_id):
    proof_id = identifier(proof_id, 'proof_id')
    row = connection.execute('SELECT payload FROM issued_proofs WHERE proof_id = ?', (proof_id,)).fetchone()
    if row is None:
        raise missing('proof')
    return decode_proof(json.loads(row['payload']))


def find_dual_proof(connection, show_id):
    for row in connection.execute('SELECT payload FROM issued_proofs ORDER BY rowid'):
        proof = decode_proof(json.loads(row['payload']))
        if proof.is_dual and proof.show_id == show_id:
            return proof
    return None
