"""Read local JSON and emit private lead or synthetic evaluation JSON to stdout."""

import argparse
import json
import sys

from . import InputError, rank
from .benchmark import compare


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError('duplicate_json_key')
        result[key] = value
    return result


def invalid_number(_):
    raise InputError('nonfinite_json_number')


def load_json(path):
    try:
        with open(path, encoding='utf-8') as file:
            return json.load(file, object_pairs_hook=unique_object, parse_constant=invalid_number)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        raise InputError('unreadable_or_invalid_json') from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    ranking = commands.add_parser('rank', help='rank approved local observations')
    ranking.add_argument('input')
    ranking.add_argument('--method', choices=('lineage', 'frequency'), default='lineage')
    benchmark = commands.add_parser('compare', help='compare rankings on a synthetic reference set')
    benchmark.add_argument('input')
    benchmark.add_argument('reference')
    args = parser.parse_args(argv)
    try:
        bundle = load_json(args.input)
        result = (rank(bundle, method=args.method) if args.command == 'rank'
                  else compare(bundle, load_json(args.reference)))
    except InputError as exc:
        print(f'stickerlead: {exc}', file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
