# Root catalog entries

An optional `catalog_entries` list in a table's volume settings appends explicit reference entries after its ordinary generated rows. Existing ordinary rows keep their keys and values. Dependent tables can select the added entries through the usual foreign keys and mapped generation rules.

```json
{
  "rows": 45,
  "age_days": [2500, 3000],
  "catalog_entries": [
    {
      "service_specification_id": "SS-RFS-VOIP",
      "name": "Voip Resource Service",
      "specification_type": "resource_facing",
      "service_type": "voip",
      "lifecycle_status": "active"
    }
  ]
}
```

This option supports generic, unbound root tables with an explicit `rows` volume, a primary key and no foreign keys. It rejects tables bound to a behavior, pack concept, usage element or derived projection. Parent-dependent catalog entries require a separate generation recipe.

Every entry must supply its complete primary key and every required column except generated lifetime columns. Required lifecycle fields must be present and use a non-final status. Unknown columns, null required values, invalid types, values outside declared lists or numeric bounds, duplicate entry keys and collisions with ordinary keys raise an error. Integer literals must fit their declared integer type. Numeric literals must be finite. Optional date and timestamp literals accept ISO strings. Timestamp literals must have no timezone offset.

Lifetime columns remain under native generation. The entry starts at the oldest age in `age_days`, or one year before the configured history span when that setting is absent, and has no end. Random churn and the table's `end_share` apply only to ordinary rows. Supplied start, creation and end fields are rejected. A final readback check requires every supplied literal to remain present and unchanged after generation.

The SID template appends one active resource-facing specification for each of its nine service types and one customer-facing specification for each of its five fixed-service families. Resource-facing services select only resource-facing specifications. Customer-facing services and product-to-service specification mappings select customer-facing specifications compatible with the product family. Address qualifications name a requested product specification, a fixed-plan offering for that product, its exact product-to-service specification mapping and the mapped customer-facing specification of the same family. Checks must fall within all three catalogue effective intervals. Product-to-service specification mappings exclude device and add-on families through their declared volume filter. The original catalog rows remain available.
