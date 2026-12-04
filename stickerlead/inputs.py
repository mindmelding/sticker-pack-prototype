"""Strict boundary for local BUO-90/93/95 inputs; no pointer resolution."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

KINDS = {'creator_wording', 'community_language', 'visual_moment'}
MEDIA = {'video', 'stream', 'audio'}
PRIVATE = r'private://[a-z0-9][a-z0-9/_.-]{2,120}'
SOURCE_ID = r'src_[a-z0-9][a-z0-9-]{2,39}'
CREATOR_ID = r'cr_[a-z0-9][a-z0-9-]{2,39}'
TIMESTAMP = r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])'


class InputError(ValueError):
    """Structural diagnostic, deliberately omitting input values."""


def demand(condition, code, at):
    if not condition:
        raise InputError(f'{code} at {at}')


def shape(value, required, optional, at, *, extensions=False):
    demand(isinstance(value, dict), 'expected_object', at)
    demand(required <= value.keys(), 'missing_fields', at)
    demand(all(key in required or key in optional or
               (extensions and isinstance(key, str) and key.startswith('x_'))
               for key in value), 'unsupported_fields', at)
    return value


def array(value, at):
    demand(isinstance(value, list), 'expected_list', at)
    return value


def matches(value, pattern, at, code='invalid_identifier'):
    demand(isinstance(value, str) and re.fullmatch(pattern, value) is not None, code, at)
    return value


def timestamp(value, at):
    matches(value, TIMESTAMP, at, 'invalid_timestamp')
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise InputError(f'invalid_timestamp at {at}') from None


def normalize(text):
    """Normalize only literal typography, not word order or internal punctuation."""
    text = unicodedata.normalize('NFC', text).translate(str.maketrans('‘’“”', "''\"\""))
    text = ' '.join(text.split()).lower()
    return unicodedata.normalize('NFC', text.strip(" .!?,;:…\"“”"))


def phrase(value, at):
    demand(isinstance(value, str) and 0 < len(value) <= 80 and
           not any((unicodedata.category(c) in {'Cc', 'Cs'} and c not in '\t\n\r')
                   or c in '<>' for c in value) and
           any(c.isalnum() for c in value), 'invalid_phrase', at)
    return value


def flags(value, at):
    return sorted({matches(flag, r'[a-z][a-z0-9_]{0,79}', at, 'invalid_flag')
                   for flag in array(value, at)})


def span(row, source, at):
    start, end = row.get('start_ms'), row.get('end_ms')
    demand(type(start) is int and type(end) is int and 0 <= start < end <= 2**53-1,
           'invalid_span', at)
    duration = source.get('duration_s')
    demand(duration is None or Decimal(end) / 1000 <= Decimal(str(duration)),
           'span_exceeds_source_duration', at)
    return {'start_s': start / 1000, 'end_s': end / 1000}


def read_source(row, as_of, at):
    shape(row, {'id', 'creator_id', 'kind', 'permission'},
          {'url', 'private_ref', 'captured_at', 'duration_s'}, at, extensions=True)
    matches(row['id'], SOURCE_ID, at)
    matches(row['creator_id'], CREATOR_ID, at)
    demand(row['kind'] in ('video', 'stream', 'audio', 'post', 'other'),
           'unsupported_source_kind', at)
    demand('private_ref' in row or 'url' in row, 'missing_source_locator', at)
    if 'private_ref' in row:
        matches(row['private_ref'], PRIVATE, at, 'invalid_pointer')
    if 'url' in row:
        matches(row['url'], r'https://[^\s]+', at, 'invalid_source_url')
    if 'duration_s' in row:
        duration = row['duration_s']
        demand(type(duration) in (int, float) and 0 <= duration <= 2**53-1,
               'invalid_duration', at)
    p = shape(row['permission'], {'status'}, {'scope', 'granted_at', 'expires_at', 'evidence_ref'}, at)
    demand(p['status'] == 'granted' and {'scope', 'granted_at', 'evidence_ref'} <= p.keys(),
           'missing_active_permission', at)
    scope = array(p['scope'], at)
    demand(bool(scope) and all(s in ('preview_only', 'sticker_pack') for s in scope),
           'unsupported_permission_scope', at)
    matches(p['evidence_ref'], PRIVATE, at, 'invalid_pointer')
    grant = timestamp(p['granted_at'], at)
    expiry = timestamp(p['expires_at'], at) if 'expires_at' in p else None
    demand(grant <= as_of and (expiry is None or as_of < expiry),
           'permission_not_current_as_of', at)
    if 'x_community' in row:
        community_keys(row, at)
    return row


def community_keys(source, at):
    """Namespaced corroboration keys. One source may bridge several keys."""
    m = shape(source['x_community'], {'source_type', 'provider', 'text_included'},
              {'topic_id', 'independent_lineage_ids', 'post_ids', 'permalinks',
               'private_refs', 'reference_count', 'approver_roles', 'review_reasons'}, at)
    demand(source['kind'] == 'post' and m['text_included'] is False and
           m['source_type'] in ('community_external_public', 'community_approved_export'),
           'unsupported_community_metadata', at)
    provider = matches(m['provider'], r'[a-z0-9][a-z0-9.-]{0,79}', at)
    ids = [matches(v, r'[a-zA-Z0-9_.:-]{1,64}', at)
           for v in array(m.get('independent_lineage_ids', []), at)]
    keys = [('community_shared', value) for value in ids]
    if 'topic_id' in m:
        topic = matches(m['topic_id'], r'[^\s\x00-\x1f\x7f]{1,256}', at)
        keys.append(('community_topic', provider, topic))
    if 'url' in source:
        keys.append(('community_url', source['url']))
    elif 'topic_id' not in m:
        keys.append(('community_private_fallback', source['private_ref']))
    return keys


@dataclass(frozen=True)
class Observation:
    source_id: str
    kind: str
    text: str
    evidence: dict
    identity: tuple
    flags: tuple


def captions(bundle, sources, at):
    shape(bundle, {'document', 'creator_segments', 'review_ref'}, set(), at)
    review_ref = matches(bundle['review_ref'], PRIVATE, at, 'invalid_pointer')
    doc = shape(bundle['document'], {'schema_version', 'source_id', 'provenance', 'segments'}, {'summary'}, at)
    demand(doc['schema_version'] == '1.0', 'unsupported_caption_version', at)
    sid = matches(doc['source_id'], SOURCE_ID, at)
    demand(sid in sources, 'unknown_source', at)
    source = sources[sid]
    demand(source['kind'] in MEDIA, 'incompatible_source_origin', at)
    p = shape(doc['provenance'], {'input_format', 'input_sha256', 'importer_version'},
              {'input_ref', 'byte_order_mark', 'source_metadata'}, at)
    demand(p['input_format'] in ('srt', 'webvtt', 'whisper_json') and p['importer_version'] == '1.0',
           'unsupported_caption_provenance', at)
    digest = matches(p['input_sha256'], r'[0-9a-f]{64}', at, 'invalid_digest')
    if p.get('input_ref') is not None:
        matches(p['input_ref'], PRIVATE, at, 'invalid_pointer')
    segments = {}
    for i, s in enumerate(array(doc['segments'], at)):
        loc = f'{at}.segments[{i}]'
        shape(s, {'segment_id', 'start_ms', 'end_ms', 'text', 'review_flags'}, {'speaker'}, loc)
        segment_id = matches(s['segment_id'], r'seg_[a-f0-9]{12}', loc)
        demand(segment_id not in segments, 'duplicate_segment_id', loc)
        demand(isinstance(s['text'], str) and bool(s['text'].strip()), 'invalid_caption_text', loc)
        segments[segment_id] = s, span(s, source, loc), flags(s['review_flags'], loc)
    for i, pick in enumerate(array(bundle['creator_segments'], at)):
        loc = f'{at}.creator_segments[{i}]'
        shape(pick, {'segment_id'}, {'excerpt'}, loc)
        segment_id = matches(pick['segment_id'], r'seg_[a-f0-9]{12}', loc)
        demand(segment_id in segments, 'missing_caption_segment', loc)
        s, bounds, review_flags = segments[segment_id]
        text = phrase(pick.get('excerpt', s['text']), loc)
        if 'excerpt' in pick:
            pattern = r'(?<!\w)' + re.escape(text) + r'(?!\w)'
            demand(re.search(pattern, s['text']) is not None, 'excerpt_not_in_caption', loc)
        pointer = {'type': 'normalized_caption', 'segment_id': segment_id,
                   'caption_input_sha256': digest, 'attribution_review_ref': review_ref}
        if p.get('input_ref'):
            pointer['caption_input_ref'] = p['input_ref']
        yield Observation(sid, 'creator_wording', text,
                          {'contract_evidence': {'source_id': sid, **bounds}, 'pointer': pointer},
                          (sid, 'caption', segment_id, text), tuple(review_flags))


def annotation(row, sources, at):
    shape(row, {'source_id', 'kind', 'text', 'observation_ref'}, {'start_ms', 'end_ms', 'review_flags'}, at)
    sid = matches(row['source_id'], SOURCE_ID, at)
    demand(sid in sources, 'unknown_source', at)
    source = sources[sid]
    kind = row['kind']
    demand(isinstance(kind, str) and kind in KINDS, 'unsupported_observation_kind', at)
    review_flags = flags(row.get('review_flags', []), at)
    if kind == 'community_language':
        demand('x_community' in source, 'incompatible_source_origin', at)
        demand(not ({'start_ms', 'end_ms'} & row.keys()), 'unsupported_thread_span', at)
        bounds = {}
        ids = source['x_community'].get('independent_lineage_ids', [])
        if len(set(ids)) > 1:
            review_flags = sorted(set(review_flags) | {'conflicting_lineage_ids'})
    else:
        allowed = {'video', 'stream'} if kind == 'visual_moment' else MEDIA
        demand(source['kind'] in allowed, 'incompatible_source_origin', at)
        bounds = span(row, source, at)
    ref = matches(row['observation_ref'], PRIVATE, at, 'invalid_pointer')
    return Observation(sid, kind, phrase(row['text'], at),
                       {'contract_evidence': {'source_id': sid, **bounds},
                        'pointer': {'type': 'reviewer_observation', 'observation_ref': ref}},
                       (sid, 'annotation', ref), tuple(review_flags))
