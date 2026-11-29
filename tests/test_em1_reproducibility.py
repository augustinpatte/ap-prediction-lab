import json
from pathlib import Path

from appl.em1_paper.reproducibility import build_snapshot


def test_snapshot_hashes_only_explicit_safe_inputs_and_is_repeatable(tmp_path):
    source=tmp_path/'src/appl';source.mkdir(parents=True)
    (source/'sample.py').write_text('x = 1\n')
    (tmp_path/'.env').write_text('secret-must-not-appear')
    protected=tmp_path/'data/processed/priceset_a2';protected.mkdir(parents=True)
    (protected/'outcomes.parquet').write_text('protected-outcome-must-not-appear')
    first=build_snapshot(tmp_path);second=build_snapshot(tmp_path)
    assert first==second and not first['confirmatory_ready']
    assert first['runtime_source_sha256'].keys()=={'src/appl/sample.py'}
    assert 'secret-must-not-appear' not in json.dumps(first)
    assert 'protected-outcome-must-not-appear' not in json.dumps(first)
    assert all('.env' not in key and 'outcomes' not in key for key in first['protocol_file_sha256'])
    old=first['runtime_source_sha256']['src/appl/sample.py']
    (source/'sample.py').write_text('x = 2\n')
    assert build_snapshot(tmp_path)['runtime_source_sha256']['src/appl/sample.py']!=old
