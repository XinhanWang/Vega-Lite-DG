"""Validated run configuration and stable per-sample seeds."""
import hashlib
import warnings
from pathlib import Path

from generation import KINDS, GENERATOR_VERSION
from generation.controls import ORIGINAL_KINDS
from generation.sampling_policy import validate as validate_sampling
from .io import read

ROOT = Path(__file__).resolve().parent.parent
CONTRACT = 'compact-v4'


def load_config(file):
    p = Path(file)
    if p.suffix in ('.yaml', '.yml'):
        import yaml
        cfg = yaml.safe_load(p.read_text(encoding='utf-8'))
    else:
        cfg = read(p)
    if not isinstance(cfg, dict):
        raise ValueError('Config must be an object')
    known = {'seed', 'counts', 'controls', 'workers', 'target_side', 'notes', 'native', 'postprocess_native', 'sampling', 'render_workers'}
    if set(cfg) - known:
        raise ValueError('Unknown configuration keys: ' + str(set(cfg) - known))
    legacy = [key for key in ('native', 'postprocess_native') if cfg.pop(key, False)]
    if legacy:
        warnings.warn('VSR/Matplotlib outputs were removed; ignoring legacy options: ' + ', '.join(legacy), stacklevel=2)
    cfg.setdefault('seed', 20261110)
    cfg.setdefault('counts', dict.fromkeys(ORIGINAL_KINDS, 1))
    cfg.setdefault('controls', {})
    cfg.setdefault('workers', 2)
    cfg.setdefault('target_side', 1036)
    if not isinstance(cfg['counts'], dict):
        raise ValueError('counts must be an object')
    for kind, count in cfg['counts'].items():
        if kind not in KINDS or not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ValueError(f'Invalid count: {kind}={count}')
    for key, minimum in [('seed', 0), ('workers', 1), ('target_side', 64)]:
        if not isinstance(cfg[key], int) or isinstance(cfg[key], bool) or cfg[key] < minimum:
            raise ValueError(f'{key} must be an integer >= {minimum}')
    if 'render_workers' in cfg and (type(cfg['render_workers']) is not int or cfg['render_workers'] < 1):
        raise ValueError('render_workers must be a positive integer')
    if not isinstance(cfg['controls'], dict) or set(cfg['controls']) - {'all', *KINDS}:
        raise ValueError('controls must be an object keyed by all or chart kind')
    if any(not isinstance(value, dict) for value in cfg['controls'].values()):
        raise ValueError('Each controls entry must be an object')
    if 'sampling' in cfg:
        validate_sampling(cfg['sampling'], KINDS)
    return cfg


def task_seed(base, kind, index):
    return int.from_bytes(hashlib.sha256(f'{base}:{kind}:{index}'.encode()).digest()[:4], 'big') % (2**31 - 1)


