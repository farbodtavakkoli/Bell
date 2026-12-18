# Care resolution scenarios

The SID example conditions closure outcomes on the exact ticket service. Mobile technical tickets use remote repair, education or no-fault outcomes. Fixed-access technical tickets retain technician-dispatch scenarios. Billing, order and device tickets use outcomes appropriate to those causes. A care escalation does not force a technician-dispatch label. Repair work orders require a field-work outcome and an eligible fixed service.

Resolution time uses the existing ticket-type ranges and scales them by the closure mechanism. Remote repair, education, credit and no-fault outcomes have factors of 0.35, 0.25, 0.4 and 0.5. Dispatch and device replacement retain a factor of 1.0 and the existing field-work timing. These weights and factors are illustrative scenario assumptions, not measured operator targets or universal product-speed rules.

The ticket status-history recipe sets `reopen_share` to 0.05, an illustrative chance for a resolved ticket to revisit an active state before its final completion. Its mean history volume is five changes per ticket so complete paths can be represented. The keyed selection preserves reproducibility. History row capacity and the reporting cut-off affect how many complete cycles are visible. Same-customer follow-up tickets remain a separate mechanism.
