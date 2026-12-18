"""Eligible partner types on existing party ownership, using existing relative weights."""
import json
from pathlib import Path


TABLES = []
_saved = json.loads((Path(__file__).parent / 'spec_settings.json').read_text())
_weights = _saved['supply_chain.partner']['columns']['partner_type']['value_weights']
SETTINGS = {'commercial.partner': {'columns': {'partner_type': {
    'weights_by': {'by': 'party_id.party_type', 'values': {
        'individual': {name: weight for name, weight in _weights.items()
                       if name in {'authorized_dealer', 'field_contractor'}},
        'organization': dict(_weights),
    }},
}}}}
