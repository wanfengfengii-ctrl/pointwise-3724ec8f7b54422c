from dataclasses import dataclass

from film.screenings import Screening, read_screening
from narration.revisions import ScriptRevision
from narration.scripts import get_script_revision
from proof.alignment import AffineRelation, normalize_candidates
from proof.gaps import FilmGap, derive_gaps
from screening_runtime import fields, identifier, integer, invalid


def parse_starts(raw):
    if not isinstance(raw, list) or len(raw) != 2:
        raise invalid('starts must list exactly two local beats')
    beats = tuple(sorted(integer(value, 'start') for value in raw))
    if beats[0] == beats[1]:
        raise invalid('starts must name two different local beats')
    return beats


@dataclass(frozen=True)
class ProofDraft:
    proof_id: str
    screening: Screening
    revision: ScriptRevision
    gaps: tuple[FilmGap, ...]
    candidates: tuple[AffineRelation, ...]
    starts: tuple[int, int] | None = None


def _prepare(connection, data, names):
    fields(data, *names)
    proof_id = identifier(data['proof_id'], 'proof_id')
    show_id = identifier(data['show_id'], 'show_id')
    screening = read_screening(connection, show_id)
    revision = get_script_revision(connection, data['segment_id'], data['revision_id'])
    candidates = normalize_candidates(data['candidates'])
    edition = screening.edition
    return ProofDraft(proof_id, screening, revision, derive_gaps(edition.timebase, edition.dialogue), candidates)


def prepare_proof(connection, data):
    return _prepare(connection, data, ('proof_id', 'show_id', 'segment_id', 'revision_id', 'candidates'))


def prepare_dual_proof(connection, data):
    draft = _prepare(connection, data, ('proof_id', 'show_id', 'segment_id', 'revision_id', 'candidates', 'starts'))
    return ProofDraft(
        draft.proof_id, draft.screening, draft.revision, draft.gaps, draft.candidates,
        parse_starts(data['starts']),
    )
