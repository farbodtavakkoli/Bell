"""Prepare the complete reference scenario from the shared SID specification.

The scenario declares synthetic workload assumptions. It does not select an
engine, workspace, catalog, authentication profile or evaluation configuration.
"""
from copy import deepcopy
from datetime import date
from hashlib import sha256
import argparse
import json
import math
from pathlib import Path

from care_fiber_scenarios import activate_care, activate_fiber
from business_setup_fees import activate as activate_setup_fees
from credit_posting import activate as activate_credits
from field_completion import activate as activate_completion
from subscription_exposure import activate as activate_exposure
from topup_preferences import activate as activate_topup_preferences
from visit_execution import activate as activate_visits

from telco_synthetic_data_framework import __version__
from telco_synthetic_data_framework.generate import World, draft_volumes
from telco_synthetic_data_framework.packs import draft_binding
from telco_synthetic_data_framework.spec import load_spec, validate_spec

HERE = Path(__file__).resolve().parent
EXAMPLE = HERE.parent
MANIFEST = EXAMPLE / 'scenarios/reference.json'
ABSENT = object()


def scenario():
    """Load a new copy of the reference assumptions."""
    return json.loads(MANIFEST.read_text(encoding='utf-8'))


def _replace(mapping, path, value, expected=ABSENT):
    if not path or not all(isinstance(key, str) and key for key in path):
        raise ValueError('Override paths must contain nonempty field names')
    target = mapping
    for key in path[:-1]:
        if key not in target or not isinstance(target[key], dict):
            raise ValueError('Unknown override parent: ' + '.'.join(path))
        target = target[key]
    current = target.get(path[-1], ABSENT)
    if current != expected:
        raise ValueError('Reference source changed; review override: ' + '.'.join(path))
    target[path[-1]] = deepcopy(value)


def _world_arguments(settings, customers, start, end, seed):
    result = deepcopy(settings)
    for key, value in {'customers': customers, 'start': start, 'end': end, 'seed': seed}.items():
        if value is not None:
            result[key] = value.isoformat() if isinstance(value, date) else value
    for name in ['customers', 'seed']:
        if isinstance(result[name], bool) or not isinstance(result[name], int):
            raise ValueError(name + ' must be an integer')
    if result['customers'] < 1:
        raise ValueError('customers must be positive')
    try:
        first, last = date.fromisoformat(result['start']), date.fromisoformat(result['end'])
    except (TypeError, ValueError) as error:
        raise ValueError('start and end must be ISO calendar dates') from error
    if last < first:
        raise ValueError('end must not precede start')
    for name in ['churn_share', 'net_growth_share', 'history_years']:
        value = result[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(name + ' must be finite and nonnegative')
    return result


def prepare(spec=None, *, customers=None, start=None, end=None, seed=None):
    """Return independent specification, binding and world dictionaries.

    Population, dates and seed can be supplied by the caller. Other assumptions
    come from the checked-in scenario. A changed source mapping fails explicitly
    rather than silently applying an override to a different behavior.
    """
    manifest = scenario()
    if manifest.get('recipe_version') != '1.0':
        raise ValueError('Unsupported reference recipe version')
    settings = _world_arguments(manifest['world'], customers, start, end, seed)
    result = deepcopy(spec) if spec is not None else load_spec(EXAMPLE / 'schema_spec.json')
    if 'consumer_fiber_monthly_pricing' not in manifest['activations']:
        raise ValueError('Reference scenario requires monthly fiber pricing')
    result = activate_fiber(result)
    binding = draft_binding(result)
    volumes = draft_volumes(result, settings['customers'])
    activations = {'consumer_fiber_monthly_pricing': None, 'declared_care_channels': activate_care,
                   'actual_field_execution': activate_visits, 'sla_credit_posting': activate_credits,
                   'joint_field_completion': activate_completion,
                   'admitted_subscription_exposure': activate_exposure,
                   'physical_business_setup_fees': activate_setup_fees,
                   'preferred_topup_channels': activate_topup_preferences}
    names = manifest['activations']
    if len(names) != len(set(names)) or any(name not in activations for name in names):
        raise ValueError('Unknown or duplicate reference activation')
    for name in names:
        if activations[name] is not None:
            binding = activations[name](binding)
    for change in manifest['parameter_overrides']:
        _replace(binding['parameters'], change['path'], change['value'], change.get('expected', ABSENT))
    for change in manifest['effect_overrides']:
        selected = [effect for effect in binding.get('effects', [])
                    if all(effect.get(key, ABSENT) == value for key, value in change['selector'].items())]
        if len(selected) != 1:
            raise ValueError('Reference effect selector must match exactly once')
        _replace(selected[0], change['path'], change['value'], change.get('expected', ABSENT))
    for change in manifest['volume_overrides']:
        if change['table'] not in volumes:
            raise ValueError('Unknown reference volume: ' + change['table'])
        for key, value in change['values'].items():
            _replace(volumes[change['table']], [key], value, change['expected'].get(key, ABSENT))
    world = World(seed=settings['seed'], start=date.fromisoformat(settings['start']),
                  end=date.fromisoformat(settings['end']), customers=settings['customers'], volumes=volumes,
                  churn_share=settings['churn_share'], history_years=settings['history_years'],
                  net_growth_share=settings['net_growth_share']).to_dict()
    errors = validate_spec(result)
    if errors:
        raise ValueError('Invalid reference schema: ' + '; '.join(errors))
    return result, binding, world


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def write_project(output, *, customers=None, start=None, end=None, seed=None):
    """Write fresh project inputs without replacing an existing project."""
    output = Path(output)
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError('Output must be a new or empty project directory')
    spec, binding, world = prepare(customers=customers, start=start, end=end, seed=seed)
    manifest = scenario()
    receipt = {'recipe_version': manifest['recipe_version'], 'generator_version': __version__,
               'scenario_sha256': _digest(manifest), 'schema_sha256': _digest(spec),
               'binding_sha256': _digest(binding), 'world_sha256': _digest(world)}
    output.mkdir(parents=True, exist_ok=True)
    for name, value in [('schema_spec.json', spec), ('binding.json', binding), ('world.json', world),
                        ('scenario.json', manifest), ('recipe.json', receipt)]:
        (output / name).write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path, help='New or empty project directory')
    parser.add_argument('--customers', type=int)
    parser.add_argument('--start', help='ISO date, inclusive')
    parser.add_argument('--end', help='ISO date, inclusive')
    parser.add_argument('--seed', type=int)
    args = parser.parse_args()
    try:
        receipt = write_project(args.out, customers=args.customers, start=args.start, end=args.end, seed=args.seed)
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(receipt, sort_keys=True))


if __name__ == '__main__':
    main()
