# Coverage generation

Mapped coverage generation connects an entity to resources that meet its declared attributes and effective location history. It uses declared foreign keys and public history tables. Missing values cannot establish a coverage match.

## Inventory expansion

A `records` behavior can name one `reference_choices` output in `expand_choice`. It emits one record for each eligible choice whose lifetime spans the parent's lifetime. Set `lifetime` to `inherit`. Existing parent filters, presets, variants and other reference choices still apply.

The expanded choice accepts the usual `match` and `where` mappings. Optional `when` filters apply to the parent. Conditional `rules` add `choice_where` filters when the parent satisfies the rule's `where` filters. All applicable filters must pass. An applicable expansion with no eligible resource raises a generation error.

When the parent does not satisfy `when`, the behavior emits the ordinary parent record with a null expanded reference. Conditional expansion therefore requires a nullable output and `required: false`. The expanded output cannot also appear in a preset, variant, source path, numeric range or rule preset. `when` and conditional choice `rules` are supported only for the expanded output.

## Effective interval realizations

A `versions` behavior can use `source_intervals` to align output boundaries with public effective intervals:

```json
{
  "kind": "versions",
  "table": "service.cfs_rfs_relationship",
  "parent": "service.customer_facing_service",
  "choices": "service.resource_facing_service",
  "needs": [
    "service.customer_facing_service",
    "service.resource_facing_service",
    "service.service_location_history"
  ],
  "include_history": true,
  "fields": {
    "value": "resource_facing_service_id",
    "start": "valid_from",
    "end": "valid_to"
  },
  "choice_matches": {
    "service_specification_id.service_type": "service_specification_id.service_type"
  },
  "source_intervals": {
    "table": "service.service_location_history",
    "entity": "customer_facing_service_id",
    "start": "valid_from",
    "end": "valid_to",
    "value": "geographic_address_id.geographic_area_id",
    "choice": "access_node_id.geographic_area_id",
    "where": {
      "service_specification_id.service_type": [
        "fiber_broadband", "dsl_broadband", "fixed_wireless"
      ]
    }
  }
}
```

`entity` must reference the parent key. `start` and `end` must be direct date or timestamp columns. `value` is the required source attribute and `choice` is its matching resource attribute. Paths may follow single-column foreign keys. `choice_matches` adds required resource-to-parent attribute equality. Both sides must be present.

Intervals use half-open boundaries. The behavior clips them to the parent lifetime and rejects gaps, overlaps and missing compatible resources. Resources must span each emitted interval. `choice_where` and applicable `choice_rules` remain active. Parents outside the `source_intervals.where` filter receive one lifetime realization with the ordinary attribute and choice filters.

`source_intervals` requires `include_history: true`. It rejects `current_column`, `exclusive_choices: true`, `metadata`, `choice_preferences`, `unrestricted_share`, `interval_hours` and `change_share`. These options would require additional assignment or scheduling semantics. Ordinary `versions` behaviors retain their existing behavior. Required `choice_matches` cannot be combined with explicit metadata assignments.

### Simultaneous realizations

An optional `source_intervals.additional_choice` mapping selects a second resource for a configured share of parents:

```json
"additional_choice": {
  "share": 0.10,
  "where": {"service_specification_id.service_type": ["fiber_broadband"]},
  "distinct_by": "access_node_id"
}
```

`share` must be a number from zero to one. Optional `where` filters apply to the parent. The keyed cohort selection stays the same across that parent's source intervals. The second resource must satisfy every original family, location, filter and lifetime requirement. Its key and non-null `distinct_by` value must differ from the first resource. `distinct_by` follows a declared path to a string or integer grouping value.

Selected parents receive two concurrent bridge rows for each source interval. If a selected parent lacks a compatible distinct choice, generation fails. The original choice, row identity and keyed values remain unchanged. Parents outside the source interval filter receive their ordinary single realization. Omitting the option or setting its share to zero preserves single-choice behavior.

Different resource anchors demonstrate simultaneous resource realization. Physical route protection or independence still requires evidence across the complete underlying topology and access histories.

## SID fixed-access scope

The SID template supplies fiber, DSL and Ethernet access inventory in every market. Fiber, DSL and fixed wireless follow the effective service-location market, including customer moves. Dedicated internet and Ethernet services have no geographic constraint. Their resource access paths remain internally consistent, but the template does not enforce regional reach or customer proximity for those service types.

The template generates one active resource realization per customer service, with a second distinct access anchor for a keyed ten-percent cohort of eligible fiber services. That share is a synthetic workload setting. Both realizations follow effective location changes. This model does not simulate optical branch occupancy, protected circuits or complete physical network routing.
