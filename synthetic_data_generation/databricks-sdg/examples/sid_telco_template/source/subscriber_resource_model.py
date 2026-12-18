"""Explicit subscriber provenance separate from shared network inventory."""
TABLES = []
COLUMNS = {
    'network.sim': ['allocation_product_id STRING -> commercial.product | Subscriber line owning this SIM profile, empty only for unallocated stock'],
    'service.resource_facing_service': ['realization_customer_facing_service_id STRING -> service.customer_facing_service | Subscriber component realized here, empty for shared network services'],
}
