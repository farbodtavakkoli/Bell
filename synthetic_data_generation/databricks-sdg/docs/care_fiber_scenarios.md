# Support channels and consumer fiber pricing

The SID helper `source/care_fiber_scenarios.py` provides two independent, optional scenario choices. Neither changes core defaults.

`activate_care(binding)` lets service-problem contacts use the interaction table's declared channel mix. It removes the fixed call-center channel from the two mobile and fixed-service follow-ups. The contact opportunities, underlying problem, contact timing and unresolved `ticket_created` outcome stay intact. First-contact resolution remains calculated from actual interaction outcomes. The scenario does not impose a channel resolution rate or an overall resolution target.

`activate_fiber(spec)` declares monthly recurring consumer-fiber catalogue prices. Its source amount is sampled uniformly from USD 50–200, followed by the existing home-internet factor of 0.9, price rounding, historical price steps and any declared prepaid discount. The resulting latest postpaid catalogue charges are approximately USD 45–180 per month. These are illustrative assumptions, not observed operator prices. Other product families and nonrecurring charges retain their existing price generation.

The tariff behavior continues to assign 300, 1,000, 2,000 and 5,000 Mbps tiers by within-family catalogue price rank. Billing uses the generated price history and existing discounts and proration. Usage generation remains unchanged. No exact revenue ratio, usage correlation, billed monthly average or real-market calibration is promised.

Both helpers return copies and reject an existing conflicting configuration. Apply them to the consuming project's specification and binding before generation. Inspect the chosen assumptions for the intended operator scenario.
