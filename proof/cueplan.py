"""Frozen-reading occupancy used when a host asks for a temporary cue window."""

from fractions import Fraction

from proof.alignment import parse_rational
from proof.dispatch import ProofEnvelope
from screening_runtime import fields, invalid


def parse_window(raw, proof: ProofEnvelope):
    if not isinstance(raw, list) or len(raw) != 2:
        raise invalid('film_span must be a half-open interval with two endpoints')
    start = parse_rational(raw[0], 'film_span start')
    end = parse_rational(raw[1], 'film_span end')
    if not start < end:
        raise invalid('film_span must be nonempty')
    if not any(gap.start <= start and end <= gap.end for gap in proof.gaps):
        raise invalid('film_span must lie wholly inside one permitted gap')
    return start, end


def possible_intervals(proof: ProofEnvelope, start: int):
    """Every reading of the full narration placed at this local start."""
    local_end = start + proof.duration.beats
    return tuple(
        (relation.at(start), relation.at(local_end)) for relation in proof.candidates
    )


def affected_starts(proof: ProofEnvelope, window):
    """Starts whose every-relation footprint intersects the cue window.

    Endpoints touch without overlapping, which is not an intersection.  A start
    is affected when *any* frozen relation's reading overlaps the window.
    """
    cue_start, cue_end = window
    affected = []
    for start in proof.starts:
        for begin, finish in possible_intervals(proof, start):
            if cue_start < finish and begin < cue_end:
                affected.append(start)
                break
    return sorted(affected)
