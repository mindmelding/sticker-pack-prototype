import copy
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from stickerlead import InputError, normalize, rank
from stickerlead.benchmark import compare

FIXTURES = Path(__file__).resolve().parents[1] / 'examples' / 'lead-ranking'
AMBER = 'cr_synth-amber'
COBALT = 'cr_synth-cobalt'
WORDING, COMMUNITY, VISUAL = 'creator_wording', 'community_language', 'visual_moment'


def leads(output):
    return {(row['creator_id'], row['kind'], row['normalized_key']): row for row in output['leads']}


class StickerLeadTests(unittest.TestCase):
    def setUp(self):
        self.bundle = json.loads((FIXTURES / 'observations.json').read_text(encoding='utf-8'))
        self.reference = json.loads((FIXTURES / 'reference.json').read_text(encoding='utf-8'))

    def test_duplicate_episode_clips_and_distinct_episodes(self):
        rows = leads(rank(self.bundle))
        filler = rows[AMBER, WORDING, 'okay, console']
        phrase = rows[AMBER, WORDING, 'stack the sparks']
        self.assertEqual(filler['reasons'], {'observation_count': 7, 'distinct_source_count': 2,
                                             'lineage_count': 1, 'unflagged_lineage_count': 1,
                                             'observations_beyond_one_per_lineage': 6})
        self.assertEqual(phrase['reasons']['lineage_count'], 3)
        self.assertEqual(phrase['reasons']['observation_count'], 4)
        self.assertEqual(phrase['score']['primary'], 3)
        self.assertIn('only_one_lineage', filler['limitations'])
        self.assertEqual(sum('alias_review_ref' in item for item in phrase['evidence']), 1)
        self.assertEqual(len(phrase['lineages'][0]['observed_source_ids']), 2)

    def test_independent_threads_and_repetition(self):
        rows = leads(rank(self.bundle))
        sponsor = rows[AMBER, COMMUNITY, 'relay squirrels']
        filler = rows[AMBER, COMMUNITY, 'page loaded']
        self.assertEqual((filler['reasons']['observation_count'], filler['score']['primary']), (5, 1))
        self.assertEqual(sponsor['reasons']['lineage_count'], 2)
        self.assertTrue(all('start_s' not in item['contract_evidence'] for item in sponsor['evidence']))
        self.assertIn('not_evidence_of_creator_wording', sponsor['limitations'])

    def test_transitive_shared_community_lineage_includes_bridge_without_observations(self):
        first, second = [next(row for row in self.bundle['sources'] if row['id'] == 'src_synth-amber-thread-' + c)
                         for c in 'ab']
        bridge = copy.deepcopy(first)
        bridge['id'] = 'src_synth-amber-thread-mirror'
        bridge['x_community']['provider'] = 'mirrorforum'
        bridge['x_community']['topic_id'] = 'mirror-topic'
        first['x_community']['independent_lineage_ids'] = ['shared-first']
        second['x_community']['independent_lineage_ids'] = ['shared-second']
        bridge['x_community']['independent_lineage_ids'] = ['shared-first', 'shared-second']
        self.bundle['sources'].append(bridge)
        candidate = leads(rank(self.bundle))[AMBER, COMMUNITY, 'relay squirrels']
        self.assertEqual(candidate['score']['primary'], 1)
        self.assertEqual(len(candidate['lineages'][0]['component_source_ids']), 3)
        self.assertEqual(len(candidate['lineages'][0]['observed_source_ids']), 2)

    def test_duplicate_thread_rows_collapse_before_scoring(self):
        second = next(row for row in self.bundle['sources'] if row['id'] == 'src_synth-amber-thread-b')
        second['x_community']['topic_id'] = 'amber-topic-one'
        candidate = leads(rank(self.bundle))[AMBER, COMMUNITY, 'relay squirrels']
        self.assertEqual(candidate['score']['primary'], 1)
        self.assertEqual(candidate['reasons']['distinct_source_count'], 2)

    def test_conflicting_origins_and_creators_separated(self):
        self.bundle['observations'].append({'source_id': 'src_synth-amber-a', 'kind': VISUAL,
                                             'text': 'Stack the sparks', 'start_ms': 0, 'end_ms': 1000,
                                             'observation_ref': 'private://synthetic/observation/sparks-pose'})
        rows = leads(rank(self.bundle))
        for kind in (WORDING, VISUAL, COMMUNITY):
            lead = rows[AMBER, kind, 'stack the sparks']
            self.assertIn('same_normalized_text_in_other_origins_not_merged', lead['limitations'])
            self.assertEqual(set(lead['other_origin_types']), {WORDING, VISUAL, COMMUNITY} - {kind})
        self.assertNotIn('other_origin_types', rows[COBALT, COMMUNITY, 'stack the sparks'])
        self.assertNotEqual(rows[AMBER, COMMUNITY, 'stack the sparks']['lead_id'],
                            rows[COBALT, COMMUNITY, 'stack the sparks']['lead_id'])

    def test_metadata_and_unattributed_cues_never_create_leads(self):
        self.bundle['observations'] = []
        self.bundle['aliases'] = []
        for row in self.bundle['captions']:
            row['creator_segments'] = []
            row['document']['segments'][0]['speaker'] = 'Pretend creator'
        self.assertEqual(rank(self.bundle)['leads'], [])

    def test_exact_excerpt_is_linked_to_original_cue_not_new_timing(self):
        self.bundle['aliases'] = []
        self.bundle['captions'][0]['creator_segments'][0]['excerpt'] = 'the sparks'
        record = leads(rank(self.bundle))[AMBER, WORDING, 'the sparks']['evidence'][0]
        self.assertEqual(record['contract_evidence'], {'source_id': 'src_synth-amber-a', 'start_s': 0.0, 'end_s': 1.0})
        self.assertEqual(record['observed_text'], 'the sparks')
        self.assertEqual(record['pointer']['type'], 'normalized_caption')
        self.assertEqual(len(record['pointer']['caption_input_sha256']), 64)
        for partial in ('invented excerpt', 'he sparks'):
            self.bundle['captions'][0]['creator_segments'][0]['excerpt'] = partial
            with self.assertRaisesRegex(InputError, 'excerpt_not_in_caption'):
                rank(self.bundle)

    def test_missing_and_invalid_evidence_fail_closed(self):
        mutators = (
            ('missing_fields', lambda b: b['observations'][0].pop('observation_ref')),
            ('invalid_pointer', lambda b: b['observations'][0].update(observation_ref='https://example.invalid/note')),
            ('invalid_span', lambda b: b['observations'][0].update(end_ms=True)),
            ('span_exceeds_source_duration', lambda b: b['observations'][0].update(end_ms=31000)),
            ('unknown_source', lambda b: b['observations'][0].update(source_id='src_synth-missing')),
            ('missing_caption_segment', lambda b: b['captions'][0]['creator_segments'][0].update(segment_id='seg_111111111111')),
            ('missing_reviewed_episode_lineage', lambda b: b['episode_lineages'].clear()),
            ('missing_active_permission', lambda b: b['sources'][0]['permission'].update(status='revoked')),
            ('permission_not_current_as_of', lambda b: b['sources'][0]['permission'].update(expires_at=b['as_of'])),
        )
        for reason, update in mutators:
            with self.subTest(reason=reason):
                bundle = copy.deepcopy(self.bundle)
                update(bundle)
                with self.assertRaisesRegex(InputError, reason):
                    rank(bundle)

    def test_unsupported_inputs_and_wrong_origin(self):
        mutators = (
            ('unsupported_ranker_version', lambda b: b.update(schema_version='2.0')),
            ('unsupported_fields', lambda b: b.update(urls=['https://example.invalid/no-fetch'])),
            ('unsupported_caption_version', lambda b: b['captions'][0]['document'].update(schema_version='2.0')),
            ('unsupported_observation_kind', lambda b: b['observations'][0].update(kind='metadata_visual_guess')),
            ('incompatible_source_origin', lambda b: b['observations'][0].update(source_id='src_synth-amber-thread-a')),
            ('incompatible_source_origin', lambda b: b['observations'][-1].update(source_id='src_synth-amber-a')),
        )
        for reason, update in mutators:
            with self.subTest(reason=reason):
                bundle = copy.deepcopy(self.bundle)
                update(bundle)
                with self.assertRaisesRegex(InputError, reason):
                    rank(bundle)

    def test_alias_bounds_and_conservative_typography(self):
        self.assertEqual(normalize('  “MÉTRIC\u00a0HAT!”\t'), normalize('Me\u0301tric hat'))
        self.assertNotEqual(normalize('Not, yet'), normalize('Not yet'))
        self.assertNotEqual(normalize('Re-sort'), normalize('Resort'))
        self.assertNotEqual(normalize('Straße'), normalize('Strasse'))
        bad = copy.deepcopy(self.bundle)
        bad['aliases'][0]['canonical'] = 'Invented canonical text'
        with self.assertRaisesRegex(InputError, 'alias_lacks_observed_endpoints'):
            rank(bad)
        self.bundle['aliases'].append({**self.bundle['aliases'][0], 'canonical': 'Stack those sparks',
                                       'variant': 'Stack the sparks'})
        with self.assertRaisesRegex(InputError, 'alias_chain_or_cycle'):
            rank(self.bundle)

    def test_repeat_input_not_counted_twice_and_reused_pointer_rejected(self):
        expected = rank(self.bundle)
        self.bundle['observations'] += [self.bundle['observations'][0]]
        self.bundle['captions'] += [self.bundle['captions'][0]]
        self.assertEqual(expected, rank(self.bundle))
        self.bundle['observations'][-1] = {**self.bundle['observations'][-1], 'source_id': 'src_synth-amber-b'}
        with self.assertRaisesRegex(InputError, 'conflicting_annotation_pointer'):
            rank(self.bundle)

    def test_evidence_and_review_status_for_every_candidate(self):
        rows = rank(self.bundle)['leads']
        source_ids = {s['id'] for s in self.bundle['sources']}
        for row in rows:
            self.assertGreater(len(row['evidence']), 0)
            self.assertEqual(row['review_status'], 'needs_human_review')
            self.assertIn('rank_does_not_confer_rights', row['limitations'])
            for entry in row['evidence']:
                self.assertIn(entry['contract_evidence']['source_id'], source_ids)
                self.assertIn('pointer', entry)
        lead = leads({'leads': rows})[COBALT, VISUAL, 'toggle crown']
        self.assertEqual(lead['score'], {'primary': 2, 'unflagged_lineage_tiebreak': 1})
        self.assertIn('human_annotation_not_verified_against_media', lead['limitations'])

    def test_ordering_survives_input_shuffles(self):
        expected = rank(self.bundle)
        rng = random.Random(496)
        for field in ('sources', 'episode_lineages', 'observations', 'captions', 'aliases'):
            rng.shuffle(self.bundle[field])
        for item in self.bundle['captions']:
            rng.shuffle(item['creator_segments'])
            rng.shuffle(item['document']['segments'])
        self.assertEqual(expected, rank(self.bundle))

    def test_synthetic_lift_and_known_failure(self):
        report = compare(self.bundle, self.reference)
        by_method_k = {method: {r['k']: r for r in rows} for method, rows in report['methods'].items()}
        line, raw = by_method_k['lineage'], by_method_k['frequency']
        self.assertGreater(line[6]['hits'], raw[6]['hits'])
        self.assertEqual(line[15]['hits'], raw[15]['hits'])
        self.assertIn('battery report', {x['normalized_key'] for x in line[6]['false_positives']})
        self.assertIn('fold-out moon badge', {x['normalized_key'] for x in line[9]['relevant_below_cutoff']})
        self.reference['labels'].pop()
        self.reference['k_values'] = [3]
        with self.assertRaisesRegex(InputError, 'reference_does_not_cover_extracted_leads'):
            compare(self.bundle, self.reference)

    def test_cli_error_has_no_partial_output_or_input_values(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'bundle.json'
            path.write_text('{"secret-fixture-text":1,"secret-fixture-text":2}', encoding='utf-8')
            result = subprocess.run([sys.executable, '-m', 'stickerlead', 'rank', str(path)],
                                    cwd=FIXTURES.parents[1], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, '')
        self.assertIn('duplicate_json_key', result.stderr)
        self.assertNotIn('secret-fixture-text', result.stderr)

    def test_cli_ordering_is_byte_stable_across_hash_seeds(self):
        cmd = [sys.executable, '-m', 'stickerlead', 'rank', str(FIXTURES / 'observations.json')]
        outputs = [subprocess.check_output(cmd, cwd=FIXTURES.parents[1],
                                          env={**os.environ, 'PYTHONHASHSEED': str(seed)}) for seed in (3, 50)]
        self.assertEqual(*outputs)


if __name__ == '__main__':
    unittest.main()
