"""Extract private review leads and order them by corroboration, not repetitions."""

import hashlib
import json
from collections import defaultdict

from .inputs import (CREATOR_ID, KINDS, MEDIA, PRIVATE, SOURCE_ID, annotation, array,
                     captions, community_keys, demand, matches, normalize, phrase,
                     read_source, shape, timestamp)


class Lineages:
    """Collapse all connected source records, including bridges without observations."""

    def __init__(self, sources, episodes):
        self.parents = {sid: sid for sid in sources}
        self.basis = {}
        first_by_key = {}
        for sid, src in sorted(sources.items()):
            if 'x_community' in src:
                keys = community_keys(src, 'sources')
            elif sid in episodes:
                keys = [('episode_review', episodes[sid]['lineage_id'])]
                if 'url' in src:
                    keys.append(('episode_url', src['url']))
            else:
                keys = []
            self.basis[sid] = sorted({key[0] for key in keys})
            for key in keys:
                first = first_by_key.setdefault((src['creator_id'], key), sid)
                a, b = sorted((self.root(first), self.root(sid)))
                self.parents[b] = a
        self.components = defaultdict(list)
        for sid in sorted(sources):
            self.components[self.root(sid)].append(sid)

    def root(self, sid):
        while self.parents[sid] != sid:
            self.parents[sid] = self.parents[self.parents[sid]]
            sid = self.parents[sid]
        return sid


def read_episodes(rows, sources):
    episodes = {}
    for i, row in enumerate(array(rows, 'episode_lineages')):
        at = f'episode_lineages[{i}]'
        shape(row, {'source_id', 'lineage_id', 'review_ref'}, set(), at)
        sid = matches(row['source_id'], SOURCE_ID, at)
        demand(sid in sources and sources[sid]['kind'] in MEDIA, 'invalid_episode_source', at)
        demand(sid not in episodes, 'duplicate_episode_mapping', at)
        matches(row['lineage_id'], r'[a-z0-9][a-z0-9_.:-]{0,119}', at)
        matches(row['review_ref'], PRIVATE, at, 'invalid_pointer')
        episodes[sid] = row
    return episodes


def read_aliases(rows, literal):
    aliases = {}
    for i, row in enumerate(array(rows, 'aliases')):
        at = f'aliases[{i}]'
        shape(row, {'creator_id', 'kind', 'variant', 'canonical', 'review_ref'}, set(), at)
        creator = matches(row['creator_id'], CREATOR_ID, at)
        kind = row['kind']
        demand(isinstance(kind, str) and kind in KINDS, 'unsupported_alias_kind', at)
        variant, canonical = (normalize(phrase(row[key], at)) for key in ('variant', 'canonical'))
        entry, target = (creator, kind, variant), (creator, kind, canonical)
        demand(entry != target and entry not in aliases, 'ambiguous_alias', at)
        demand(entry in literal and target in literal, 'alias_lacks_observed_endpoints', at)
        aliases[entry] = (target, matches(row['review_ref'], PRIVATE, at, 'invalid_pointer'))
    demand(not any(target in aliases for target, _ in aliases.values()), 'alias_chain_or_cycle', 'aliases')
    return aliases


def _observation_key(o):
    return (o.source_id, o.kind, o.identity)


def read_observations(bundle, sources, episodes):
    observations = {}
    annotation_owners = {}
    selected_cues = {}
    for field, reader in (('captions', captions), ('observations', annotation)):
        for i, row in enumerate(array(bundle.get(field, []), field)):
            at = f'{field}[{i}]'
            items = reader(row, sources, at)
            if field == 'observations':
                items = (items,)
            for o in items:
                demand(o.kind == 'community_language' or o.source_id in episodes,
                       'missing_reviewed_episode_lineage', at)
                if field == 'observations':
                    ref = o.evidence['pointer']['observation_ref']
                    owner = annotation_owners.setdefault(ref, (o.source_id, o.kind))
                    demand(owner == (o.source_id, o.kind), 'conflicting_annotation_pointer', at)
                else:
                    cue_key = o.identity[:-1]
                    artifact = o.evidence['pointer']['caption_input_sha256']
                    cue = (artifact, o.evidence['contract_evidence'], o.flags)
                    demand(selected_cues.setdefault(cue_key, cue) == cue, 'conflicting_caption_cue', at)
                key = _observation_key(o)
                demand(key not in observations or observations[key] == o,
                       'conflicting_observation', at)
                observations[key] = o
    return sorted(observations.values(), key=_observation_key)


def make_lead(key, rows, lineages, episodes, method):
    creator, kind, label = key
    evidence = []
    sources_per_lineage = defaultdict(set)
    clean_lineages = set()
    limitations = ['private_editorial_lead_only', 'rank_does_not_confer_rights',
                   'lineage_based_on_supplied_records', 'evidence_not_independently_verified']
    for o, literal_key, alias_ref in rows:
        root = lineages.root(o.source_id)
        sources_per_lineage[root].add(o.source_id)
        if not o.flags:
            clean_lineages.add(root)
        entry = {**o.evidence, 'observed_text': o.text, 'literal_key': literal_key,
                 'lineage_component': root, 'review_flags': list(o.flags)}
        if o.source_id in episodes:
            episode = episodes[o.source_id]
            entry['episode_lineage'] = {'id': episode['lineage_id'], 'review_ref': episode['review_ref']}
        if alias_ref:
            entry['alias_review_ref'] = alias_ref
        evidence.append(entry)
    lines = len(sources_per_lineage)
    raw = len({o.identity[:-1] if o.identity[1] == 'caption' else o.identity
               for o, _, _ in rows})
    clean = len(clean_lineages)
    if lines == 1:
        limitations.append('only_one_lineage')
    if any(o.flags for o, _, _ in rows):
        limitations.append('some_evidence_flagged_for_review')
    if any(ref for _, _, ref in rows):
        limitations.append('grouping_uses_reviewed_alias')
    if kind == 'community_language':
        limitations.append('not_evidence_of_creator_wording')
    elif kind == 'visual_moment':
        limitations.append('human_annotation_not_verified_against_media')
    else:
        limitations.append('confirm_attribution_and_exact_wording_against_source')
    # Display only a genuinely observed variant of the canonical key, never the alias rule itself.
    display_observation = min((o for o, literal, _ in rows if literal == label),
                              key=lambda o: (bool(o.flags), _observation_key(o)))
    display = ' '.join(display_observation.text.split())
    lead_id = 'lead_' + hashlib.sha256(json.dumps(key, ensure_ascii=True).encode('ascii')).hexdigest()[:24]
    return {
        'lead_id': lead_id, 'creator_id': creator, 'kind': kind, 'title': display,
        'normalized_key': label, 'review_status': 'needs_human_review',
        'evidence': evidence, 'limitations': limitations,
        'lineages': [{'component': root, 'observed_source_ids': sorted(members),
                      'component_source_ids': lineages.components[root],
                      'key_types': sorted({name for s in lineages.components[root] for name in lineages.basis[s]}),
                      'has_unflagged_evidence': root in clean_lineages}
                     for root, members in sorted(sources_per_lineage.items())],
        'reasons': {'observation_count': raw, 'distinct_source_count': len({o.source_id for o, _, _ in rows}),
                    'lineage_count': lines, 'unflagged_lineage_count': clean,
                    'observations_beyond_one_per_lineage': raw - lines},
        'score': {'primary': lines if method == 'lineage' else raw,
                  'unflagged_lineage_tiebreak': clean if method == 'lineage' else None},
    }


def rank(bundle, *, method='lineage'):
    """Return JSON-serializable private leads. Invalid/unsupported inputs fail closed."""
    demand(method in ('lineage', 'frequency'), 'unsupported_method', 'method')
    shape(bundle, {'schema_version', 'as_of', 'sources'},
          {'episode_lineages', 'captions', 'observations', 'aliases'}, 'input')
    demand(bundle['schema_version'] == '1.0', 'unsupported_ranker_version', 'input')
    as_of = timestamp(bundle['as_of'], 'as_of')
    sources = {}
    for i, row in enumerate(array(bundle['sources'], 'sources')):
        at = f'sources[{i}]'
        source = read_source(row, as_of, at)
        demand(source['id'] not in sources, 'duplicate_source', at)
        sources[source['id']] = source
    episodes = read_episodes(bundle.get('episode_lineages', []), sources)
    lineages = Lineages(sources, episodes)
    observations = read_observations(bundle, sources, episodes)
    literal_keys = [(sources[o.source_id]['creator_id'], o.kind, normalize(o.text)) for o in observations]
    aliases = read_aliases(bundle.get('aliases', []), set(literal_keys))
    groups = defaultdict(list)
    textual_overlaps = defaultdict(set)
    for o, key in zip(observations, literal_keys):
        target, ref = aliases.get(key, (key, None))
        groups[target].append((o, key[2], ref))
        textual_overlaps[key[0], key[2]].add(key[1])
    leads = []
    for key, rows in groups.items():
        lead = make_lead(key, rows, lineages, episodes, method)
        peers = {kind for _, literal, _ in rows for kind in textual_overlaps[key[0], literal]} - {key[1]}
        if peers:
            lead['limitations'].append('same_normalized_text_in_other_origins_not_merged')
            lead['other_origin_types'] = sorted(peers)
        leads.append(lead)
    leads.sort(key=lambda lead: (-lead['score']['primary'],
                                 -(lead['score']['unflagged_lineage_tiebreak'] or 0),
                                 lead['creator_id'], lead['kind'], lead['normalized_key']))
    return {'schema_version': '1.0', 'as_of': bundle['as_of'], 'method': method,
            'visibility': 'private_review_only', 'leads': leads}
