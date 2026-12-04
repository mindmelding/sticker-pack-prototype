"""Compare the same extracted lead pool using lineage and raw frequency."""

from .inputs import CREATOR_ID, KINDS, array, demand, matches, normalize, phrase, shape
from .rank import rank


def compare(bundle, reference):
    shape(reference, {'schema_version', 'k_values', 'labels'}, set(), 'reference')
    demand(reference['schema_version'] == '1.0', 'unsupported_reference_version', 'reference')
    labels = {}
    for i, row in enumerate(array(reference['labels'], 'reference.labels')):
        at = f'reference.labels[{i}]'
        shape(row, {'creator_id', 'kind', 'normalized_key', 'relevant', 'rationale'}, set(), at)
        creator = matches(row['creator_id'], CREATOR_ID, at)
        kind = row['kind']
        demand(isinstance(kind, str) and kind in KINDS, 'unsupported_label_kind', at)
        label = phrase(row['normalized_key'], at)
        demand(label == normalize(label) and type(row['relevant']) is bool and
               isinstance(row['rationale'], str) and bool(row['rationale'].strip()),
               'invalid_label', at)
        key = creator, kind, label
        demand(key not in labels, 'duplicate_label', at)
        labels[key] = row
    ks = array(reference['k_values'], 'reference.k_values')
    demand(bool(ks) and all(type(k) is int and 0 < k <= len(labels) for k in ks),
           'invalid_cutoff', 'reference.k_values')

    report = {'evaluation': 'synthetic_editorial_reference_not_audience_performance',
              'labeled_lead_count': len(labels), 'methods': {}}
    for method in ('lineage', 'frequency'):
        ordered = [(lead['creator_id'], lead['kind'], lead['normalized_key'])
                   for lead in rank(bundle, method=method)['leads']]
        demand(set(ordered) == labels.keys(), 'reference_does_not_cover_extracted_leads', 'reference.labels')
        metrics = []
        for k in sorted(set(ks)):
            hits = sum(labels[key]['relevant'] for key in ordered[:k])
            metrics.append({'k': k, 'hits': hits, 'precision_at_k': hits / k,
                            'false_positives': [labels[key] for key in ordered[:k] if not labels[key]['relevant']],
                            'relevant_below_cutoff': [labels[key] for key in ordered[k:] if labels[key]['relevant']]})
        report['methods'][method] = metrics
    return report
