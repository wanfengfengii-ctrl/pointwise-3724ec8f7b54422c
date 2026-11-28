from dataclasses import dataclass

from film.timebase import FilmTimebase
from narration.duration import LocalDuration
from narration.rehearsal import preflight_revision
from proof.alignment import AffineRelation, normalize_candidates
from proof.gaps import FilmGap
from proof.planning import ProofDraft, parse_starts
from screening_runtime import fields, identifier, integer, invalid


PROOF_FIELDS = (
    'version', 'proof_id', 'show_id', 'edition_id', 'segment_id', 'revision_id',
    'text', 'duration', 'film_total', 'gaps', 'candidates',
)


@dataclass(frozen=True)
class ProofEnvelope:
    proof_id: str
    show_id: str
    edition_id: str
    segment_id: str
    revision_id: str
    text: str
    duration: LocalDuration
    film_total: int
    gaps: tuple[FilmGap, ...]
    candidates: tuple[AffineRelation, ...]
    starts: tuple[int, int] | None = None

    @property
    def is_dual(self):
        return self.starts is not None


def freeze_envelope(draft: ProofDraft):
    edition = draft.screening.edition
    revision = draft.revision
    return ProofEnvelope(
        draft.proof_id, draft.screening.show_id, edition.edition_id,
        revision.segment_id, revision.revision_id, revision.text, revision.duration,
        edition.timebase.total_beats, draft.gaps, draft.candidates, draft.starts,
    )


def encode_proof(proof: ProofEnvelope):
    encoded = {
        'version': 1 if proof.starts is None else 2,
        'proof_id': proof.proof_id,
        'show_id': proof.show_id,
        'edition_id': proof.edition_id,
        'segment_id': proof.segment_id,
        'revision_id': proof.revision_id,
        'text': proof.text,
        'duration': proof.duration.beats,
        'film_total': proof.film_total,
        'gaps': [[gap.start, gap.end] for gap in proof.gaps],
        'candidates': [candidate.as_dict() for candidate in proof.candidates],
    }
    if proof.starts is not None:
        encoded['starts'] = list(proof.starts)
    return encoded


def decode_gaps(raw, timebase):
    if not isinstance(raw, list):
        raise invalid('gaps must be an array')
    gaps = []
    for pair in raw:
        if not isinstance(pair, list) or len(pair) != 2:
            raise invalid('each gap must have two endpoints')
        start = integer(pair[0], 'gap start')
        end = integer(pair[1], 'gap end')
        if not 0 <= start < end <= timebase.total_beats:
            raise invalid('gap must be a nonempty span within the film')
        if gaps and start <= gaps[-1].end:
            raise invalid('gaps must be strictly ordered and separated by dialogue')
        gaps.append(FilmGap(start, end))
    return tuple(gaps)


def decode_proof(data):
    if not isinstance(data, dict):
        raise invalid('proof must be an object')
    version = integer(data.get('version'), 'version')
    if version == 1:
        fields(data, *PROOF_FIELDS)
        starts = None
    elif version == 2:
        fields(data, *PROOF_FIELDS, 'starts')
        starts = parse_starts(data['starts'])
    else:
        raise invalid('unsupported proof version')
    reading = preflight_revision(data['text'], data['duration'])
    timebase = FilmTimebase(data['film_total'])
    return ProofEnvelope(
        identifier(data['proof_id'], 'proof_id'),
        identifier(data['show_id'], 'show_id'),
        identifier(data['edition_id'], 'edition_id'),
        identifier(data['segment_id'], 'segment_id'),
        identifier(data['revision_id'], 'revision_id'),
        reading.text, reading.duration, timebase.total_beats,
        decode_gaps(data['gaps'], timebase), normalize_candidates(data['candidates']),
        starts,
    )
