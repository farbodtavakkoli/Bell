# Planned visits and actual execution

The optional `execution` object on a `visits` behavior separates the promised appointment window from actual attendance and completion. It defaults to disabled.

```json
{
  "arrival_minutes": [0, 90],
  "work_minutes": [135, 240],
  "disruption_share": 0.08,
  "disruption_hours": [12, 72],
  "missed_share": 0.03
}
```

These are illustrative synthetic assumptions, not measured operator rates. Arrival is the planned start plus an independently sampled arrival delay. A disruption adds its configured delay. Actual work completion follows arrival plus work duration, including when that falls on a later day. Planned dates remain fixed. The model does not force an on-time percentage.

A missed slot records no arrival and leaves the work pending. Attendance still in progress at the snapshot has no completion timestamp. A retry is booked after the failed attempt actually ends. Reference closure stops unfinished work without claiming success. The existing cancellation scenario remains available.

Execution sets the work outcome and completion before downstream behaviors read them. Finalization preserves that evidence and rejects changes to the promised window, attendance or actual completion. Nullable arrival, work completion and work outcome fields are required. Execution fields cannot have competing timestamp transformations.

For the SID example, `source/visit_execution.py:activate` returns an opt-in binding without changing the schema or checks. Its work-duration floor covers the example's separately inferred attendance-labor range. Those costing durations are not a measured technician timeline. Field execution does not establish a causal restoration model for network incidents. Separate dispatch calendars, technician capacity and dated repair-to-service feedback require additional mappings.
