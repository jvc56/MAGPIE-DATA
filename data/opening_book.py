#!/usr/bin/env python3
"""Build MAGPIE's opening book from a birdtest opening-rack export.

A birdtest opening-rack job simulates every full rack on the empty board,
several times over. The export holds one JSON record per simulation ("sim"):

- the rack's first sim ranks every play and reports its leaders;
- each later sim re-ranks exactly those leaders;
- every record of a rack carries the same `consensus`, whose `results` is the
  number of sims the rack had.

`pool` groups each rack's sims and pools them: for every play, each statistic
is the iteration-weighted mean over all the sims, which is the mean over every
rollout of every sim. The best play is the one with the highest pooled blended
utility, the criterion the job ranked by; ties go to pooled win%, then static
equity, then the move's notation, so the result is deterministic. The vote
(the sims that ranked each play first) is kept but does not choose.

It writes two files:

- <LEX>.pooled.jsonl: one JSON object per rack with every play's pooled
  statistics, best first. MAGPIE converts it to the opening book
  (`convert pooled2book`), which `rgs` shows on a game's first move and
  autoplay's `-book` plays from.
- <LEX>.openings.tsv: the best play of every rack, `rack<TAB>move`, after a
  header of `# key value` lines. It is a readable summary for checking the
  pooling; MAGPIE does not read it.

`validate` checks an openings file on its own.

Read untrusted exports with `python3 -I`.
"""

import argparse
import gzip
import itertools
import json
import os
from pathlib import Path
import subprocess
import tempfile

OPENINGS_FORMAT = 'magpie-openings'
OPENINGS_VERSION = 1
POOLED_FORMAT = 'magpie-pooled-openings'
POOLED_VERSION = 1
RULE = 'pooled-blended-utility'

# The header keys an openings file states, in order. MAGPIE reads them.
HEADER_KEYS = ('format', 'version', 'lexicon', 'letter_distribution', 'layout',
               'bingo_bonus', 'variant', 'rack_size', 'racks', 'rule',
               'source_job', 'source_title', 'source_export_sha256')


class ExportError(ValueError):
    """The export breaks an invariant the pooling relies on."""


def is_placement(move):
    """True for a play that places tiles, False for an exchange or a pass."""
    return not move.startswith('(') and move != 'pass'


def flatten_export(export_path, out_file):
    """Writes `rack<TAB>id<TAB>record JSON` per sim, for an external sort."""
    count = 0
    opener = gzip.open if str(export_path).endswith('.gz') else open
    with opener(export_path, 'rt', encoding='utf-8') as export:
        for line in export:
            if not line.strip():
                continue
            record = json.loads(line)
            if record.get('analysis') != 'sim':
                raise ExportError(f"record {record.get('id')} is not a sim")
            kept = {
                'id': record['id'],
                'num_moves': record['num_moves'],
                'consensus': record['consensus'],
                'moves': record['moves'],
            }
            out_file.write('%s\t%d\t%s\n' % (record['rack'], record['id'],
                                             json.dumps(kept, separators=(',', ':'))))
            count += 1
    return count


def sort_flattened(in_path, out_path, work_dir):
    env = dict(os.environ, LC_ALL='C')
    subprocess.run(['sort', '-t', '\t', '-k1,1', '-k2,2n', '-S', '1G', '-T', str(work_dir),
                    '-o', str(out_path), str(in_path)], check=True, env=env)


def pool_rack(rack, sims):
    """Pools one rack's sims (ordered by record id). Returns the pooled object."""
    consensus = sims[0]['consensus']
    for sim in sims[1:]:
        if sim['consensus'] != consensus:
            raise ExportError(f'{rack}: sims disagree on the consensus')
    if consensus['results'] != len(sims):
        raise ExportError(f"{rack}: {len(sims)} sims but consensus.results is "
                          f"{consensus['results']}")
    leaders = [move['move'] for move in sims[0]['moves']]
    if len(set(leaders)) != len(leaders):
        raise ExportError(f'{rack}: a play is listed twice in the first sim')
    for sim in sims[1:]:
        if sorted(move['move'] for move in sim['moves']) != sorted(leaders):
            raise ExportError(f"{rack}: sim {sim['id']} does not re-rank the first "
                              f"sim's leaders")

    pooled = {}
    for sim in sims:
        for move in sim['moves']:
            entry = pooled.setdefault(move['move'], {
                'move': move['move'], 'score': move['score'], 'equity': move['equity'],
                'iterations': 0, 'wp_sum': 0.0, 'bu_sum': 0.0,
                'ply_sums': [[0.0, 0.0] for _ in move['plies']], 'votes': 0,
            })
            if entry['score'] != move['score'] or abs(entry['equity'] - move['equity']) > 1e-9:
                raise ExportError(f"{rack}: {move['move']} has a different score or "
                                  f"static equity in another sim")
            if len(entry['ply_sums']) != len(move['plies']):
                raise ExportError(f"{rack}: {move['move']} reports different plies")
            iterations = move['iterations']
            entry['iterations'] += iterations
            entry['wp_sum'] += iterations * move['win_percentage']
            entry['bu_sum'] += iterations * move['blended_utility']
            for ply_idx, ply in enumerate(move['plies']):
                entry['ply_sums'][ply_idx][0] += iterations * ply['average_score']
                entry['ply_sums'][ply_idx][1] += iterations * ply['bingo_percentage']
        pooled[sim['moves'][0]['move']]['votes'] += 1

    moves = []
    for entry in pooled.values():
        iterations = entry['iterations']
        if iterations <= 0:
            raise ExportError(f"{rack}: {entry['move']} was never simulated")
        moves.append({
            'move': entry['move'],
            'score': entry['score'],
            'equity': entry['equity'],
            'iterations': iterations,
            'win_pct': entry['wp_sum'] / iterations,
            'utility': entry['bu_sum'] / iterations,
            'votes': entry['votes'],
            'plies': [[score_sum / iterations, bingo_sum / iterations]
                      for score_sum, bingo_sum in entry['ply_sums']],
        })
    # Best first: pooled utility, then pooled win%, then static equity, all
    # descending; the notation, ascending, settles exact ties.
    moves.sort(key=lambda move: move['move'])
    moves.sort(key=lambda move: (move['utility'], move['win_pct'], move['equity']),
               reverse=True)
    return {
        'rack': rack,
        'sims': len(sims),
        'top_votes': consensus['top_count'],
        'runner_up_votes': consensus['runner_up_count'],
        'no_consensus': bool(consensus['without_consensus']),
        'vote_top': consensus['top_move'],
        'ranked': max(sim['num_moves'] for sim in sims),
        'moves': moves,
    }


def iter_rack_groups(sorted_path):
    with open(sorted_path, encoding='utf-8') as sorted_file:
        rows = (line.rstrip('\n').split('\t', 2) for line in sorted_file)
        for rack, group in itertools.groupby(rows, key=lambda row: row[0]):
            yield rack, [json.loads(row[2]) for row in group]


def openings_header(config, lexicon, export_sha256, racks):
    job = config['job']
    opening = config['opening_racks']
    values = {
        'format': OPENINGS_FORMAT,
        'version': OPENINGS_VERSION,
        'lexicon': lexicon,
        'letter_distribution': job['letter_distribution'],
        'layout': job['layout'],
        'bingo_bonus': job['bingo_bonus'],
        'variant': job['variant'],
        'rack_size': opening['rack_size'],
        'racks': racks,
        'rule': RULE,
        'source_job': job['id'],
        'source_title': job['title'],
        'source_export_sha256': export_sha256,
    }
    return ''.join(f'# {key} {values[key]}\n' for key in HEADER_KEYS)


def pool(export_path, config_path, lexicon, out_dir, work_dir=None, export_sha256=''):
    config = json.loads(Path(config_path).read_text(encoding='utf-8'))
    if config['job']['job_type'] != 'opening_rack':
        raise ExportError('the job is not an opening-rack job')
    players = [player for player in config['players'] if player.get('role') == 'player']
    if len(players) != 1 or players[0]['lexicon'] != lexicon:
        raise ExportError(f'the job does not simulate {lexicon}')
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work_dir) as temp:
        flat = Path(temp) / 'flat.tsv'
        with open(flat, 'w', encoding='utf-8') as flat_file:
            num_sims = flatten_export(export_path, flat_file)
        ordered = Path(temp) / 'sorted.tsv'
        sort_flattened(flat, ordered, temp)
        flat.unlink()
        best_lines = []
        report = {'sims': num_sims, 'racks': 0, 'pooled_differs_from_vote': 0,
                  'no_consensus': 0, 'racks_by_sims': {}}
        pooled_path = out_dir / f'{lexicon}.pooled.jsonl'
        with open(pooled_path, 'w', encoding='utf-8') as pooled_file:
            pooled_file.write(json.dumps({
                'format': POOLED_FORMAT, 'version': POOLED_VERSION, 'rule': RULE,
                'lexicon': lexicon, 'source_export_sha256': export_sha256,
                'job': config}, separators=(',', ':'), sort_keys=True) + '\n')
            for rack, sims in iter_rack_groups(ordered):
                pooled = pool_rack(rack, sims)
                pooled_file.write(json.dumps(pooled, separators=(',', ':')) + '\n')
                best = pooled['moves'][0]['move']
                best_lines.append(f'{rack}\t{best}\n')
                report['racks'] += 1
                report['pooled_differs_from_vote'] += best != pooled['vote_top']
                report['no_consensus'] += pooled['no_consensus']
                key = str(pooled['sims'])
                report['racks_by_sims'][key] = report['racks_by_sims'].get(key, 0) + 1
    if report['racks'] != config['opening_racks']['total_racks']:
        raise ExportError(f"{report['racks']} racks, but the job has "
                          f"{config['opening_racks']['total_racks']}")
    openings_path = out_dir / f'{lexicon}.openings.tsv'
    with open(openings_path, 'w', encoding='utf-8') as openings_file:
        openings_file.write(openings_header(config, lexicon, export_sha256, report['racks']))
        openings_file.writelines(best_lines)
    validate_openings(openings_path)
    return report


def read_openings(path):
    """Returns (header dict, list of (rack, move)), checking the format."""
    header = {}
    rows = []
    with open(path, encoding='utf-8') as openings_file:
        for line_number, line in enumerate(openings_file, start=1):
            line = line.rstrip('\n')
            if line.startswith('#'):
                if rows:
                    raise ValueError(f'line {line_number}: header after the plays')
                key, _, value = line[1:].strip().partition(' ')
                header[key] = value
                continue
            fields = line.split('\t')
            if len(fields) != 2 or not fields[0] or not fields[1]:
                raise ValueError(f'line {line_number}: not rack<TAB>move')
            rows.append((fields[0], fields[1]))
    return header, rows


def validate_openings(path):
    header, rows = read_openings(path)
    missing = [key for key in HEADER_KEYS if key not in header]
    if missing:
        raise ValueError(f'header lacks {", ".join(missing)}')
    if header['format'] != OPENINGS_FORMAT or header['version'] != str(OPENINGS_VERSION):
        raise ValueError('not a version 1 openings file')
    rack_size = int(header['rack_size'])
    if int(header['racks']) != len(rows):
        raise ValueError(f"header says {header['racks']} racks, file has {len(rows)}")
    previous = None
    for rack, move in rows:
        if len(rack) != rack_size or not all(tile == '?' or 'A' <= tile <= 'Z' for tile in rack):
            raise ValueError(f'bad rack {rack!r}')
        if ''.join(sorted(rack)) != rack:
            raise ValueError(f'rack {rack!r} is not sorted')
        if previous is not None and rack <= previous:
            raise ValueError(f'rack {rack!r} is out of order or repeated')
        previous = rack
        if is_placement(move):
            position, _, word = move.partition(' ')
            if not position or not word:
                raise ValueError(f'{rack}: bad play {move!r}')
        elif move != 'pass' and not (move.startswith('(exch ') and move.endswith(')')):
            raise ValueError(f'{rack}: bad exchange {move!r}')
    return header, len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    commands = parser.add_subparsers(dest='command', required=True)
    pool_parser = commands.add_parser('pool', help='pool an export into an opening book')
    pool_parser.add_argument('--export', required=True, help='birdtest NDJSON export (.gz ok)')
    pool_parser.add_argument('--config', required=True, help="the job's /api/jobs/<id>/config")
    pool_parser.add_argument('--lexicon', required=True)
    pool_parser.add_argument('--out-dir', required=True)
    pool_parser.add_argument('--work-dir', help='where the external sort spills')
    pool_parser.add_argument('--export-sha256', default='')
    validate_parser = commands.add_parser('validate', help='check an openings file')
    validate_parser.add_argument('openings')
    args = parser.parse_args()
    if args.command == 'pool':
        report = pool(args.export, args.config, args.lexicon, args.out_dir, args.work_dir,
                      args.export_sha256)
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        header, racks = validate_openings(args.openings)
        print(f"{args.openings}: {racks} racks of {header['lexicon']}, valid")


if __name__ == '__main__':
    main()
