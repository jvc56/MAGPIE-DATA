import gzip
import json
from pathlib import Path
import tempfile
import unittest

from opening_book import ExportError, pool, pool_rack, read_openings, validate_openings


def play(move, iterations, win_pct, utility, equity=10.0, score=20):
    return {
        'move': move, 'score': score, 'equity': equity, 'iterations': iterations,
        'win_percentage': win_pct, 'blended_utility': utility,
        'plies': [{'ply': 0, 'average_score': 30.0, 'bingo_percentage': 20.0},
                  {'ply': 1, 'average_score': 40.0, 'bingo_percentage': 10.0}],
    }


def sim(record_id, rack, moves, consensus, num_moves=10):
    return {'id': record_id, 'rack': rack, 'analysis': 'sim', 'num_moves': num_moves,
            'consensus': consensus, 'moves': moves}


def consensus(results, top, runner_up, top_move, without=False):
    return {'results': results, 'top_count': top, 'runner_up_count': runner_up,
            'settled': True, 'without_consensus': without, 'top_move': top_move}


CONFIG = {
    'job': {'id': 'job-1', 'title': 'Test Opening Racks', 'job_type': 'opening_rack',
            'variant': 'classic', 'letter_distribution': 'english',
            'layout': 'standard15', 'bingo_bonus': 50},
    'opening_racks': {'rack_size': 7, 'total_racks': 4},
    'players': [{'role': 'player', 'lexicon': 'CSW24'}],
}


class PoolRackTest(unittest.TestCase):
    def test_two_agreeing_sims(self):
        agreed = consensus(2, 2, 0, '8G MUX')
        pooled = pool_rack('LMORTUX', [
            sim(1, 'LMORTUX', [play('8G MUX', 900, 52.0, 0.50), play('8G TUX', 100, 51.0, 0.49)],
                agreed, num_moves=100),
            sim(2, 'LMORTUX', [play('8G MUX', 300, 54.0, 0.52), play('8G TUX', 100, 50.0, 0.48)],
                agreed)])
        self.assertEqual(pooled['sims'], 2)
        self.assertEqual(pooled['ranked'], 100)
        best, second = pooled['moves']
        self.assertEqual(best['move'], '8G MUX')
        self.assertEqual(best['iterations'], 1200)
        self.assertAlmostEqual(best['win_pct'], (900 * 52.0 + 300 * 54.0) / 1200)
        self.assertAlmostEqual(best['utility'], (900 * 0.50 + 300 * 0.52) / 1200)
        self.assertEqual(best['votes'], 2)
        self.assertEqual(second['votes'], 0)
        self.assertAlmostEqual(best['plies'][1][0], 40.0)

    def test_pooling_overrides_the_vote(self):
        # Three sims rank B first by a hair; one ranks A first by a lot, on far
        # more rollouts. The vote says B; every rollout together says A.
        split = consensus(4, 3, 1, '8D B')
        sims = [sim(1, 'ABCDEFG', [play('8D A', 100000, 60.0, 0.60),
                                    play('8D B', 1000, 50.0, 0.50)], split, num_moves=50)]
        for record_id in (2, 3, 4):
            sims.append(sim(record_id, 'ABCDEFG', [play('8D B', 600, 55.1, 0.551),
                                                    play('8D A', 600, 55.0, 0.550)], split))
        pooled = pool_rack('ABCDEFG', sims)
        self.assertEqual(pooled['moves'][0]['move'], '8D A')
        self.assertEqual(pooled['vote_top'], '8D B')
        self.assertEqual(pooled['moves'][0]['votes'], 1)
        self.assertEqual(pooled['moves'][1]['votes'], 3)

    def test_exact_ties_are_ordered(self):
        tied = consensus(2, 1, 1, '8D Z', without=True)
        moves = [play('8D Z', 100, 50.0, 0.5, equity=5.0), play('8D Y', 100, 50.0, 0.5, equity=5.0),
                 play('8D X', 100, 50.0, 0.5, equity=6.0)]
        pooled = pool_rack('ABCDEFG', [sim(1, 'ABCDEFG', moves, tied),
                                       sim(2, 'ABCDEFG', list(reversed(moves)), tied)])
        self.assertTrue(pooled['no_consensus'])
        # Equity breaks the tie first, then the notation.
        self.assertEqual([move['move'] for move in pooled['moves']], ['8D X', '8D Y', '8D Z'])

    def test_broken_exports_are_refused(self):
        agreed = consensus(2, 2, 0, '8D A')
        one = [play('8D A', 10, 50.0, 0.5), play('8D B', 10, 40.0, 0.4)]
        with self.assertRaisesRegex(ExportError, 'consensus.results'):
            pool_rack('ABCDEFG', [sim(1, 'ABCDEFG', one, agreed)])
        with self.assertRaisesRegex(ExportError, 're-rank'):
            pool_rack('ABCDEFG', [sim(1, 'ABCDEFG', one, agreed),
                                  sim(2, 'ABCDEFG', [play('8D A', 10, 50.0, 0.5),
                                                     play('8D C', 10, 40.0, 0.4)], agreed)])
        with self.assertRaisesRegex(ExportError, 'static equity'):
            pool_rack('ABCDEFG', [sim(1, 'ABCDEFG', one, agreed),
                                  sim(2, 'ABCDEFG', [play('8D A', 10, 50.0, 0.5, equity=1.0),
                                                     play('8D B', 10, 40.0, 0.4)], agreed)])
        with self.assertRaisesRegex(ExportError, 'disagree on the consensus'):
            pool_rack('ABCDEFG', [sim(1, 'ABCDEFG', one, agreed),
                                  sim(2, 'ABCDEFG', one, consensus(2, 1, 1, '8D B'))])


class PoolFileTest(unittest.TestCase):
    def write_export(self, path, records):
        with gzip.open(path, 'wt', encoding='utf-8') as export:
            for record in records:
                export.write(json.dumps(record) + '\n')

    def test_pool_writes_both_files(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            agreed = consensus(2, 2, 0, '8G MUX')
            exch = consensus(2, 2, 0, '(exch VWWY)')
            records = [
                sim(5, 'VWWXYYZ', [play('(exch VWWY)', 10, 46.0, 0.45, score=0),
                                   play('(exch VWWXYY)', 10, 45.0, 0.44, score=0)], exch),
                sim(1, 'LMORTUX', [play('8G MUX', 10, 52.0, 0.5)], agreed),
                sim(9, '??AABCP', [play('8D PAyBACk', 10, 74.0, 0.7, score=94)],
                    consensus(2, 2, 0, '8D PAyBACk')),
                sim(7, 'EIITTTV', [play('pass', 10, 46.6, 0.454, score=0),
                                   play('8G VITE', 10, 46.5, 0.453)], consensus(1, 1, 0, 'pass')),
                sim(3, 'LMORTUX', [play('8G MUX', 10, 52.0, 0.5)], agreed),
                sim(2, 'VWWXYYZ', [play('(exch VWWY)', 10, 46.0, 0.45, score=0),
                                   play('(exch VWWXYY)', 10, 45.0, 0.44, score=0)], exch),
                sim(4, '??AABCP', [play('8D PAyBACk', 10, 74.0, 0.7, score=94)],
                    consensus(2, 2, 0, '8D PAyBACk')),
            ]
            export = temp / 'export.ndjson.gz'
            self.write_export(export, records)
            config = temp / 'config.json'
            config.write_text(json.dumps(CONFIG), encoding='utf-8')
            report = pool(export, config, 'CSW24', temp / 'out', export_sha256='abc')
            self.assertEqual(report['racks'], 4)
            self.assertEqual(report['sims'], 7)
            header, rows = read_openings(temp / 'out' / 'CSW24.openings.tsv')
            self.assertEqual(header['layout'], 'standard15')
            self.assertEqual(header['source_export_sha256'], 'abc')
            self.assertEqual(rows, [('??AABCP', '8D PAyBACk'), ('EIITTTV', 'pass'),
                                    ('LMORTUX', '8G MUX'), ('VWWXYYZ', '(exch VWWY)')])
            lines = (temp / 'out' / 'CSW24.pooled.jsonl').read_text(encoding='utf-8').splitlines()
            self.assertEqual(json.loads(lines[0])['format'], 'magpie-pooled-openings')
            self.assertEqual([json.loads(line)['rack'] for line in lines[1:]],
                             ['??AABCP', 'EIITTTV', 'LMORTUX', 'VWWXYYZ'])

    def test_validate_rejects_unsorted_racks(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'bad.openings.tsv'
            header = ''.join(f'# {key} 1\n' for key in (
                'lexicon', 'letter_distribution', 'layout', 'bingo_bonus', 'variant',
                'rule', 'source_job', 'source_title', 'source_export_sha256'))
            path.write_text('# format magpie-openings\n# version 1\n# rack_size 7\n# racks 1\n'
                            + header + 'MUXLORT\t8G MUX\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'not sorted'):
                validate_openings(path)


if __name__ == '__main__':
    unittest.main()
