"""Connected physical, radio, fixed, transport and cloud resource inventory.

Keys of technology subtypes are the keys of their existing generic inventories.
The generation recipes preserve parent lifetimes and use explicit placement matches.
"""
from __future__ import annotations

import re

SCHEMAS = {
    "network": ("SID Resource: Physical and Logical Resource", "Sites, physical containment, radio and fixed access, transport and cloud infrastructure."),
}
PERIOD = [
    "valid_from TIMESTAMP nn | Start of the effective inventory interval",
    "valid_to TIMESTAMP | End of the effective inventory interval, empty while current",
]

TABLES = [
    ("network.building", "An equipment shelter, exchange or building at a network site.", [
        "building_id STRING nn | Building identifier",
        "cell_site_id STRING nn -> network.site | Site containing the building",
        "building_name STRING nn | Building name",
        "building_type STRING nn in(equipment_shelter,street_cabinet,commercial_building) | Physical enclosure type",
        "floor_count INT nn range(1,30) | Number of floors", *PERIOD]),
    ("network.room", "A conditioned equipment room inside a network building.", [
        "room_id STRING nn | Room identifier",
        "building_id STRING nn -> network.building | Containing building",
        "room_name STRING nn | Room label",
        "room_type STRING nn in(equipment_room) | Room use",
        "floor_number INT nn range(0,29) | Floor containing the room",
        "cooling_capacity_kw DOUBLE nn range(1,1000) | Installed cooling capacity", *PERIOD]),
    ("network.rack", "A rack providing mounting space and power in an equipment room.", [
        "rack_id STRING nn | Rack identifier",
        "room_id STRING nn -> network.room | Containing equipment room",
        "rack_name STRING nn | Rack label",
        "rack_units INT nn range(12,52) | Available rack units",
        "power_capacity_kw DOUBLE nn range(1,40) | Rated power capacity", *PERIOD]),
    ("network.equipment", "A physical chassis mounted in a rack, shared by its logical functions.", [
        "equipment_id STRING nn | Chassis identifier",
        "rack_id STRING nn -> network.rack | Rack containing the chassis",
        "equipment_type STRING nn in(multiservice_chassis,radio_baseband,router,switch,server) | Physical chassis function",
        "vendor STRING nn in(northstar_networks,meridian_telecom,atlas_systems) | Synthetic equipment vendor",
        "serial_number STRING nn | Manufacturer serial number",
        "power_draw_watts DOUBLE nn range(20,5000) | Typical power draw",
        "administrative_state STRING nn in(unlocked,locked) | Administrative state", *PERIOD]),
    ("network.shelf", "A physical shelf in a network chassis.", [
        "shelf_id STRING nn | Shelf identifier",
        "equipment_id STRING nn -> network.equipment | Containing chassis",
        "shelf_number INT nn range(1,16) | Shelf position in the chassis",
        "supported_slot_count INT nn range(1,32) | Number of card slots", *PERIOD]),
    ("network.slot", "An addressable card slot in a physical shelf.", [
        "slot_id STRING nn | Slot identifier",
        "shelf_id STRING nn -> network.shelf | Containing shelf",
        "slot_number INT nn range(1,32) | Position within the shelf",
        "slot_type STRING nn in(line_card,control_card) | Supported card function", *PERIOD]),
    ("network.card", "A field replaceable line or control card installed in a slot.", [
        "card_id STRING nn | Card identifier",
        "slot_id STRING nn -> network.slot | Occupied slot",
        "card_type STRING nn in(line_card,control_card) | Installed card function",
        "serial_number STRING nn | Card serial number",
        "port_capacity INT nn range(1,128) | Number of supported physical ports", *PERIOD]),
    ("network.gnb", "A 5G NR base station deployed on the site's physical baseband chassis.", [
        "gnb_id STRING nn | gNodeB identifier",
        "cell_site_id STRING nn -> network.site | Serving site",
        "equipment_id STRING nn -> network.equipment | Baseband chassis at this site",
        "gnb_name STRING nn | Base station name",
        "tracking_area_code INT nn range(1,65535) | 5G tracking area code",
        "deployment_mode STRING nn in(nsa,sa,dual_mode) | 5G deployment mode", *PERIOD]),
    ("network.enodeb", "An LTE base station deployed on the site's physical baseband chassis.", [
        "enodeb_id STRING nn | eNodeB identifier",
        "cell_site_id STRING nn -> network.site | Serving site",
        "equipment_id STRING nn -> network.equipment | Baseband chassis at this site",
        "enodeb_name STRING nn | Base station name",
        "tracking_area_code INT nn range(1,65535) | LTE tracking area code", *PERIOD]),
    ("network.sector", "A directional radio sector shared by LTE and NR cells on one site.", [
        "sector_id STRING nn | Sector identifier",
        "cell_site_id STRING nn -> network.site | Radio site",
        "sector_number INT nn range(1,6) | Sector number used by the generic radio inventory",
        "azimuth_degrees INT nn range(0,359) | Antenna azimuth",
        "electrical_tilt_degrees DOUBLE nn range(0,15) | Electrical downtilt", *PERIOD]),
    ("network.carrier", "A deployed radio technology and frequency-band carrier at a site.", [
        "carrier_id STRING nn | Carrier identifier",
        "cell_site_id STRING nn -> network.site | Radio site",
        "technology STRING nn in(lte,nr) | Air interface",
        "frequency_band STRING nn in(low_band,mid_band,mmwave) | Frequency band class",
        "center_frequency_mhz DOUBLE nn range(600,40000) | Nominal carrier center frequency",
        "bandwidth_mhz INT nn range(5,400) | Channel bandwidth", *PERIOD]),
    ("network.nr_cell", "The NR subtype of a generated radio cell, preserving its traffic and performance identity.", [
        "radio_cell_id STRING nn -> network.radio_cell | Generic NR cell identifier",
        "gnb_id STRING nn -> network.gnb | NR base station at the same site",
        "sector_id STRING nn -> network.sector | Same site and sector as the generic cell",
        "carrier_id STRING nn -> network.carrier | Matching NR carrier and frequency band",
        "numerology INT nn range(0,4) | NR subcarrier-spacing numerology",
        "duplex_mode STRING nn in(fdd,tdd) | Duplex mode", *PERIOD]),
    ("network.lte_cell", "The LTE subtype of a generated radio cell, preserving its traffic and performance identity.", [
        "radio_cell_id STRING nn -> network.radio_cell | Generic LTE cell identifier",
        "enodeb_id STRING nn -> network.enodeb | LTE base station at the same site",
        "sector_id STRING nn -> network.sector | Same site and sector as the generic cell",
        "carrier_id STRING nn -> network.carrier | Matching LTE carrier and frequency band",
        "duplex_mode STRING nn in(fdd,tdd) | Duplex mode", *PERIOD]),
    ("network.imei", "The equipment-identity registry for customer devices, including blocked identities.", [
        "device_id STRING nn -> network.device | Device owning this equipment identity",
        "imei STRING nn | IMEI copied from the device inventory",
        "registration_status STRING nn in(registered,blocked) | Equipment identity register state",
        "block_reason STRING in(lost_stolen) | Reason a registered identity is blocked"]),
    ("network.olt", "The optical-line-terminal subtype of the fixed access-node inventory.", [
        "access_node_id STRING nn -> network.access_node | Generic OLT access-node identifier",
        "pon_technology STRING nn in(gpon,xgs_pon) | Technology copied from the access node",
        "max_subscribers_per_pon INT nn range(16,128) | Supported optical split ratio", *PERIOD]),
    ("network.dslam", "The DSL access multiplexer subtype of the fixed access-node inventory.", [
        "access_node_id STRING nn -> network.access_node | Generic DSLAM access-node identifier",
        "dsl_technology STRING nn in(vdsl2) | DSL technology copied from the access node",
        "vectoring_enabled BOOLEAN nn | Whether vectoring is enabled", *PERIOD]),
    ("network.splitter", "A passive optical splitter under one optical line terminal.", [
        "splitter_id STRING nn | Passive splitter identifier",
        "access_node_id STRING nn -> network.olt | Parent OLT, using its inherited access-node key",
        "splitter_number INT nn range(1,32) | Splitter position under the OLT",
        "split_ratio INT nn range(16,128) | Number of customer-facing optical branches",
        "insertion_loss_db DOUBLE nn range(10,25) | Optical insertion loss", *PERIOD]),
    ("network.ont", "The optical-network-terminal subtype of actual customer-premises equipment.", [
        "customer_premises_equipment_id STRING nn -> network.customer_premises_equipment | Generic ONT equipment identifier",
        "splitter_id STRING -> network.splitter | Current serving optical splitter resolved from service access history, empty for spare equipment",
        "pon_serial_number STRING nn | Optical equipment serial copied from inventory",
        "ethernet_port_count INT nn range(1,8) | Customer-facing Ethernet ports",
        "connected_at TIMESTAMP | Creation time of the current optical attachment, empty for spare equipment", *PERIOD]),
    ("network.router", "The router function of a physical transport chassis.", [
        "equipment_id STRING nn -> network.equipment | Physical router chassis identifier",
        "routing_role STRING nn in(aggregation) | Transport topology role",
        "routing_protocol STRING nn in(ospf_isis_bgp) | Supported control-plane protocols",
        "max_throughput_gbps INT nn range(10,100000) | Rated switching throughput", *PERIOD]),
    ("network.switch", "The Ethernet-switch function of a physical transport chassis.", [
        "equipment_id STRING nn -> network.equipment | Physical switch chassis identifier",
        "switching_role STRING nn in(access,aggregation,data_center) | Switching role",
        "vlan_capacity INT nn range(1,4094) | Supported VLAN count", *PERIOD]),
    ("network.interface", "An equipment interface supporting logical transport circuits.", [
        "interface_id STRING nn | Interface identifier",
        "equipment_id STRING nn -> network.equipment | Owning chassis",
        "resource_port_id STRING -> network.port | Mapped physical access port when present on this chassis",
        "interface_number INT nn range(1,128) | Interface position within the chassis",
        "interface_type STRING nn in(ethernet) | Interface medium",
        "speed_mbps DOUBLE nn range(1,1000000) | Configured interface speed",
        "mtu_bytes INT nn range(576,9216) | Maximum transmission unit",
        "administrative_state STRING nn in(unlocked,locked) | Administrative state", *PERIOD]),
    ("network.circuit", "A provisioned logical circuit whose endpoints terminate the existing physical link.", [
        "circuit_id STRING nn | Logical circuit identifier",
        "transport_link_id STRING nn -> network.link | Underlying physical link",
        "a_interface_id STRING nn -> network.interface | Interface on the first endpoint chassis",
        "z_interface_id STRING nn -> network.interface | Interface on the second endpoint chassis",
        "capacity_mbps DOUBLE nn range(1,1000000) | Committed circuit capacity",
        "circuit_type STRING nn in(ethernet_private_line) | Logical transport product",
        "protection_type STRING nn in(unprotected) | Protection provided by this single-link circuit", *PERIOD]),
    ("network.cluster", "A compute cluster supporting packet core and network applications at a network site.", [
        "cluster_id STRING nn | Compute cluster identifier",
        "cell_site_id STRING nn -> network.site | Hosting network site",
        "cluster_name STRING nn | Compute cluster name",
        "cluster_type STRING nn in(edge_cloud) | Deployment tier",
        "orchestrator STRING nn in(kubernetes) | Workload orchestration platform", *PERIOD]),
    ("network.host", "A physical compute host participating in a network cloud cluster.", [
        "host_id STRING nn | Host identifier",
        "cluster_id STRING nn -> network.cluster | Compute cluster",
        "equipment_id STRING nn -> network.equipment | Server chassis at the same site",
        "hostname STRING nn | Host name",
        "cpu_cores INT nn range(8,256) | Installed physical CPU cores",
        "memory_gb INT nn range(32,4096) | Installed RAM", *PERIOD]),
    ("network.virtual_machine", "A virtualized packet-core or network application running on a physical host.", [
        "virtual_machine_id STRING nn | Virtual machine identifier",
        "host_id STRING nn -> network.host | Hosting compute node",
        "vm_name STRING nn | Virtual machine name",
        "workload_role STRING nn in(packet_core,kubernetes_worker) | Network workload function",
        "vcpu_count INT nn range(1,64) | Allocated virtual CPUs",
        "memory_gb INT nn range(1,256) | Allocated RAM",
        "operating_system STRING nn in(linux) | Guest operating system", *PERIOD]),
    ("network.mobile_core_node", "A virtualized EPC or 5G-core network function attached to its actual compute host.", [
        "mobile_core_node_id STRING nn | Core network function identifier",
        "virtual_machine_id STRING nn -> network.virtual_machine | Hosting packet-core VM",
        "node_name STRING nn | Core function name",
        "core_function STRING nn in(amf,smf,upf,mme,hss,pgw) | 5G core or EPC network function",
        "supported_generation STRING nn in(5g,4g) | Mobile generation served",
        "administrative_state STRING nn in(unlocked,locked) | Administrative state", *PERIOD]),
    ("network.kubernetes_node", "A Kubernetes worker backed by a worker-role virtual machine.", [
        "kubernetes_node_id STRING nn | Kubernetes node identifier",
        "virtual_machine_id STRING nn -> network.virtual_machine | Worker VM; the cluster is reached through its host",
        "node_name STRING nn | Kubernetes node name",
        "kubernetes_version STRING nn in(1.31,1.32) | Kubernetes minor version",
        "schedulable BOOLEAN nn | Whether application workloads can be scheduled", *PERIOD]),
    ("network.container", "A network-application container placed on a Kubernetes worker.", [
        "container_id STRING nn | Container identifier",
        "kubernetes_node_id STRING nn -> network.kubernetes_node | Scheduling worker",
        "container_name STRING nn | Container workload name",
        "application_type STRING nn in(telemetry_collector,policy_engine,assurance_analytics) | Network application role",
        "cpu_limit_cores DOUBLE nn range(0.1,8) | CPU resource limit",
        "memory_limit_mb INT nn range(128,16384) | Memory resource limit", *PERIOD]),
]

COLUMNS = {
    "service.resource_facing_service": ["access_node_id STRING -> network.access_node | Fixed-access coverage anchor, empty for non-access resource services"],
    "network.access_node": ["equipment_id STRING nn -> network.equipment | Physical multiservice chassis in the same market"],
    "network.port": [
        "equipment_id STRING nn -> network.equipment | Chassis containing this network-facing physical port",
        "card_id STRING nn -> network.card | Installed physical line card containing the port"],
}


COLUMN_OVERRIDES = {
    "network.port": {"access_node_id": "access_node_id STRING -> network.access_node | Fixed access function hosted on this chassis, when present"},
}


def records(table, parent, *, preset=None, **extra):
    return {"kind": "records", "table": table, "parent": parent,
            "needs": sorted({parent} | {v["table"] for v in extra.get("reference_choices", {}).values()}),
            "fields": {}, "lifetime": "inherit", "preset": preset or {}, **extra}


def choice(table, match, *, where=None, required=True):
    return {"table": table, "match": match, "where": where or {}, "required": required}


_SITE_PATH = "rack_id.room_id.building_id.cell_site_id"
_EQUIPMENT = choice("network.equipment", {_SITE_PATH: "cell_site_id"},
                    where={"equipment_type": ["radio_baseband"]})
_RADIO_MATCH = {"cell_site_id": "cell_site_id"}
_CELL_CHOICES = {
    "sector_id": choice("network.sector", {"cell_site_id": "cell_site_id", "sector_number": "sector"}),
    "carrier_id": choice("network.carrier", {"cell_site_id": "cell_site_id", "technology": "technology", "frequency_band": "frequency_band"}),
}
BEHAVIORS = [
    records("network.access_node", "reference.geographic_area",
            fields={"start": "commissioned_date"},
            lifetime_ownership={"parent": "residency", "references": {
                "resource_specification_id": "admission", "equipment_id": "residency"}},
            reference_choices={
                "resource_specification_id": {"table": "network.resource_specification", "required": True,
                    "match_record": {"resource_type": "node_type", "technology": "technology"}},
                "equipment_id": {"table": "network.equipment", "required": True,
                    "match_record": {_SITE_PATH + ".geographic_area_id": "geographic_area_id"},
                    "where": {"equipment_type": ["multiservice_chassis"]}}},
            preset={"port_count": 64, "ports_in_use": 8, "administrative_state": "unlocked", "operational_state": "enable"},
            variants=[{"node_type": "olt", "technology": "gpon"}, {"node_type": "olt", "technology": "xgs_pon"},
                      {"node_type": "dslam", "technology": "vdsl2"}, {"node_type": "ethernet_aggregation", "technology": "ethernet"}]),
    records("service.resource_facing_service", "service.service_specification", preset={"service_status": "active"},
            fields={"start": "start_date", "end": "end_date"},
            expanded_lifetime={"parent": "admission", "choice": "residency"},
            where={"specification_type": ["resource_facing"]},
            expand_choice="access_node_id", reference_choices={"access_node_id": {
                **choice("network.access_node", {}, required=False),
                "when": {"service_type": ["fiber_broadband", "dsl_broadband", "fixed_wireless", "dedicated_internet", "ethernet"]},
                "rules": [
                    {"where": {"service_type": ["fiber_broadband"]}, "choice_where": {"technology": ["gpon", "xgs_pon"]}},
                    {"where": {"service_type": ["dsl_broadband"]}, "choice_where": {"technology": ["vdsl2"]}},
                    {"where": {"service_type": ["fixed_wireless", "dedicated_internet", "ethernet"]}, "choice_where": {"technology": ["ethernet"]}}]}}),
    {"kind": "versions", "table": "service.cfs_rfs_relationship", "parent": "service.customer_facing_service",
     "fields": {"value": "resource_facing_service_id", "start": "valid_from", "end": "valid_to"},
     "needs": ["service.customer_facing_service", "service.resource_facing_service", "service.service_location_history"],
     "choices": "service.resource_facing_service", "include_history": True,
     "choice_matches": {"service_specification_id.service_type": "service_specification_id.service_type"},
     "source_intervals": {"table": "service.service_location_history", "entity": "customer_facing_service_id",
         "start": "valid_from", "end": "valid_to", "value": "geographic_address_id.geographic_area_id",
         "choice": "access_node_id.geographic_area_id",
         "additional_choice": {"share": .10, "distinct_by": "access_node_id",
             "where": {"service_specification_id.service_type": ["fiber_broadband"]}},
         "where": {"service_specification_id.service_type": ["fiber_broadband", "dsl_broadband", "fixed_wireless"]}}},
    records("network.site", "reference.geographic_area", repeat=2, lifetime="event",
            fields={"start": "commissioned_date"}, age_days=[2500, 7000]),
    records("network.building", "network.site", preset={"floor_count": 1},
            rules=[{"where": {"site_type": ["macro"]}, "preset": {"building_type": "equipment_shelter"}},
                   {"where": {"site_type": ["small_cell"]}, "preset": {"building_type": "street_cabinet"}},
                   {"where": {"site_type": ["indoor_das"]}, "preset": {"building_type": "commercial_building"}}]),
    records("network.room", "network.building", preset={"room_type": "equipment_room", "floor_number": 0, "cooling_capacity_kw": 20.0}),
    records("network.rack", "network.room", preset={"rack_units": 42, "power_capacity_kw": 12.0}),
    records("network.equipment", "network.rack", preset={"administrative_state": "unlocked"},
            variants=[{"equipment_type": "multiservice_chassis", "power_draw_watts": 600.0},
                      {"equipment_type": "radio_baseband", "power_draw_watts": 900.0},
                      {"equipment_type": "router", "power_draw_watts": 350.0},
                      {"equipment_type": "switch", "power_draw_watts": 200.0},
                      {"equipment_type": "server", "power_draw_watts": 500.0}]),
    records("network.shelf", "network.equipment", preset={"shelf_number": 1, "supported_slot_count": 4}),
    records("network.slot", "network.shelf", variants=[{"slot_number": i, "slot_type": "control_card" if i == 1 else "line_card"} for i in range(1, 5)]),
    records("network.card", "network.slot", preset={"port_capacity": 16}, source_paths={"card_type": "slot_type"}),
    records("network.gnb", "network.site", preset={"deployment_mode": "dual_mode"}, reference_choices={"equipment_id": _EQUIPMENT}),
    records("network.enodeb", "network.site", reference_choices={"equipment_id": _EQUIPMENT}),
    records("network.sector", "network.site",
            numeric_ranges={"electrical_tilt_degrees": [2.0, 10.0]},
            variants=[{"sector_number": i} for i in range(1, 7)],
            variant_numeric_ranges=[{"azimuth_degrees": [(i-1)*60, (i-1)*60+29]}
                                    for i in range(1, 7)]),
    records("network.carrier", "network.site", variants=[
        {"technology": "lte", "frequency_band": "low_band", "center_frequency_mhz": 750.0, "bandwidth_mhz": 10},
        {"technology": "lte", "frequency_band": "mid_band", "center_frequency_mhz": 1900.0, "bandwidth_mhz": 20},
        {"technology": "nr", "frequency_band": "low_band", "center_frequency_mhz": 650.0, "bandwidth_mhz": 20},
        {"technology": "nr", "frequency_band": "mid_band", "center_frequency_mhz": 3500.0, "bandwidth_mhz": 100},
        {"technology": "nr", "frequency_band": "mmwave", "center_frequency_mhz": 28000.0, "bandwidth_mhz": 400}]),
    records("network.nr_cell", "network.radio_cell", where={"technology": ["nr"]},
            preset={"numerology": 1, "duplex_mode": "tdd"},
            rules=[{"where": {"frequency_band": ["low_band"]}, "preset": {"numerology": 0, "duplex_mode": "fdd"}},
                   {"where": {"frequency_band": ["mmwave"]}, "preset": {"numerology": 3}}],
            reference_choices={"gnb_id": choice("network.gnb", _RADIO_MATCH), **_CELL_CHOICES}),
    records("network.lte_cell", "network.radio_cell", where={"technology": ["lte"]}, preset={"duplex_mode": "fdd"},
            reference_choices={"enodeb_id": choice("network.enodeb", _RADIO_MATCH), **_CELL_CHOICES}),
    records("network.imei", "network.device", preset={"registration_status": "registered", "block_reason": None}, source_paths={"imei": "imei"},
            rules=[{"where": {"device_status": ["lost_stolen"]}, "preset": {"registration_status": "blocked", "block_reason": "lost_stolen"}}]),
    records("network.olt", "network.access_node", where={"node_type": ["olt"]},
            preset={"max_subscribers_per_pon": 64}, source_paths={"pon_technology": "technology"},
            rules=[{"where": {"technology": ["xgs_pon"]}, "preset": {"max_subscribers_per_pon": 128}}]),
    records("network.dslam", "network.access_node", where={"node_type": ["dslam"]}, preset={"vectoring_enabled": True}, source_paths={"dsl_technology": "technology"}),
    records("network.splitter", "network.olt",
            variants=[{"splitter_number": i, "split_ratio": ratio}
                      for i, ratio in enumerate((16, 32, 32, 64), 1)],
            variant_numeric_ranges=[{"insertion_loss_db": bounds}
                                    for bounds in ([13., 14.], [16., 17.5], [16., 17.5], [19., 21.])]),
    records("network.ont", "network.customer_premises_equipment", where={"equipment_type": ["ont"]},
            preset={"ethernet_port_count": 4, "splitter_id": None, "connected_at": None}, source_paths={"pon_serial_number": "serial_number"}),
    records("network.router", "network.equipment", where={"equipment_type": ["router"]},
            preset={"routing_role": "aggregation", "routing_protocol": "ospf_isis_bgp", "max_throughput_gbps": 400}),
    records("network.switch", "network.equipment", where={"equipment_type": ["switch"]}, preset={"switching_role": "aggregation", "vlan_capacity": 4094}),
    records("network.interface", "network.port", preset={"interface_type": "ethernet", "mtu_bytes": 9000, "administrative_state": "unlocked"},
            source_paths={"equipment_id": "equipment_id", "interface_number": "port_number", "speed_mbps": "capacity_mbps"}),
    records("network.circuit", "network.link", preset={"circuit_type": "ethernet_private_line", "protection_type": "unprotected"},
            source_paths={"capacity_mbps": "capacity_mbps"},
            reference_choices={"a_interface_id": choice("network.interface", {"resource_port_id": "a_resource_port_id"}),
                               "z_interface_id": choice("network.interface", {"resource_port_id": "z_resource_port_id"})}),
    records("network.cluster", "network.site", where={"site_type": ["indoor_das"]}, preset={"cluster_type": "edge_cloud", "orchestrator": "kubernetes"}),
    records("network.host", "network.cluster", preset={"cpu_cores": 64, "memory_gb": 512},
            reference_choices={"equipment_id": choice("network.equipment", {_SITE_PATH: "cell_site_id"}, where={"equipment_type": ["server"]})}),
    records("network.virtual_machine", "network.host", preset={"vcpu_count": 8, "memory_gb": 32, "operating_system": "linux"},
            variants=[{"workload_role": "packet_core"}, {"workload_role": "kubernetes_worker"}]),
    records("network.mobile_core_node", "network.virtual_machine", where={"workload_role": ["packet_core"]},
            preset={"administrative_state": "unlocked"},
            variants=[{"core_function": f, "supported_generation": "5g" if f in ("amf", "smf", "upf") else "4g"} for f in ("amf", "smf", "upf", "mme", "hss", "pgw")]),
    records("network.kubernetes_node", "network.virtual_machine", where={"workload_role": ["kubernetes_worker"]}, preset={"schedulable": True}),
    records("network.container", "network.kubernetes_node", preset={"cpu_limit_cores": 1.0, "memory_limit_mb": 2048},
            variants=[{"application_type": a} for a in ("telemetry_collector", "policy_engine", "assurance_analytics")]),
]

# Existing generic builders retain their responsibilities. These matches connect
# their inventory to physical containment before dependent tables are generated.
EFFECTS = [
    {"type": "match", "table": "network.radio_cell", "column": "frequency_band", "by": "network.radio_cell.technology",
     "map": {"lte": ["low_band", "mid_band"], "nr": ["low_band", "mid_band", "mmwave"]}},
    {"type": "match", "table": "network.access_node", "column": "equipment_id",
     "attribute": _SITE_PATH + ".geographic_area_id", "by": "network.access_node.geographic_area_id", "same_value": True,
     "among": {"equipment_type": ["multiservice_chassis"]}},
    {"type": "match", "table": "network.port", "column": "card_id",
     "attribute": "slot_id.shelf_id.equipment_id", "by": "network.equipment.equipment_id", "same_value": True,
     "among": {"card_type": ["line_card"]}},
]

SERVICE_FAMILIES = {
    "mobile": ["mobile_voice", "mobile_data"],
    "fiber_broadband": ["fiber_broadband"], "dsl_broadband": ["dsl_broadband"],
    "fixed_wireless": ["fixed_wireless"], "voip": ["voip"],
    "dedicated_internet": ["dedicated_internet"], "ethernet": ["ethernet"],
}
ADDITIONAL_EFFECTS = [
    {"type": "match", "table": "commercial.product_spec_service_spec", "column": "service_specification_id",
     "attribute": "service_type", "by": "commercial.product_specification.product_family",
     "map": SERVICE_FAMILIES, "among": {"specification_type": ["customer_facing"]}},
]

REPLACE_BEHAVIORS = {
    "network.port": {
        "kind": "records", "table": "network.port", "parent": "network.equipment",
        "parent_column": "equipment_id", "fields": {"start": "valid_from", "end": "valid_to"},
        "needs": ["network.equipment", "network.card", "network.access_node"], "lifetime": "inherit",
        "variants": [{"port_number": number} for number in range(1, 5)],
        "preset": {"operational_state": "enable"},
        "rules": [{"where": {"equipment_type": [kind]}, "preset": {"capacity_mbps": speed}}
                  for kind, speed in (("multiservice_chassis", 10000), ("radio_baseband", 25000),
                                      ("router", 100000), ("switch", 25000), ("server", 10000))],
        "reference_choices": {
            "card_id": choice("network.card", {"slot_id.shelf_id.equipment_id": "equipment_id"},
                              where={"card_type": ["line_card"]}),
            "access_node_id": choice("network.access_node", {"equipment_id": "equipment_id"}, required=False),
        },
    },
    "network.link": {
        "kind": "links", "table": "network.link", "parent": "network.port",
        "parent_column": "a_resource_port_id", "fields": {"other_port": "z_resource_port_id", "speed": "capacity_mbps"},
        "needs": ["network.port", "network.equipment"], "node_table": "network.equipment",
        "port_node": "equipment_id", "port_capacity": "capacity_mbps",
    },
}

# Behavior outputs are populated by mapped builders rather than random extra rows.
VOLUMES = {name: {"per": next(b["parent"] for b in BEHAVIORS if b["table"] == name), "mean": 0}
           for name, *_ in TABLES}
VOLUMES["service.service_specification"] = {
    "rows": 45, "age_days": [2500, 3000],
    "catalog_entries": [
        {"service_specification_id": "SS-RFS-" + kind.upper().replace("_", "-"),
         "name": kind.replace("_", " ").title() + " Resource Service",
         "specification_type": "resource_facing", "service_type": kind, "lifecycle_status": "active"}
        for kind in ("mobile_voice", "mobile_data", "messaging", "fiber_broadband", "fixed_wireless",
                     "dsl_broadband", "voip", "dedicated_internet", "ethernet")],
}
VOLUMES["commercial.product_spec_service_spec"] = {
    "per": "commercial.product_specification", "via": ["product_specification_id"], "mean": 1.2,
    "where": {"product_family": list(SERVICE_FAMILIES)},
}
VOLUMES["network.site"] = {"per": "reference.geographic_area", "via": ["geographic_area_id"], "mean": 0}
VOLUMES["service.cfs_rfs_relationship"] = {"per": "service.customer_facing_service", "mean": 0}
VOLUMES["network.access_node"] = {"per": "reference.geographic_area", "mean": 0}
VOLUMES["service.resource_facing_service"] = {"per": "service.service_specification", "mean": 0}
REPLACE_BEHAVIORS["service.resource_access_history"] = {
    "kind": "versions", "table": "service.resource_access_history", "parent": "service.resource_facing_service",
    "fields": {"value": "access_node_id", "start": "valid_from", "end": "valid_to"},
    "needs": ["service.resource_facing_service", "network.access_node"], "choices": "network.access_node",
    "where": {"service_specification_id.service_type": ["fiber_broadband", "dsl_broadband", "fixed_wireless", "dedicated_internet", "ethernet"]},
    "current_column": "access_node_id", "include_history": True, "change_share": .12,
    "choice_matches": {"geographic_area_id": "access_node_id.geographic_area_id"},
    "choice_rules": [
        {"where": {"service_specification_id.service_type": ["fiber_broadband"]}, "choice_where": {"technology": ["gpon", "xgs_pon"]}},
        {"where": {"service_specification_id.service_type": ["dsl_broadband"]}, "choice_where": {"technology": ["vdsl2"]}},
        {"where": {"service_specification_id.service_type": ["fixed_wireless", "dedicated_internet", "ethernet"]}, "choice_where": {"technology": ["ethernet"]}}]}



def _column_settings(column):
    body = column.partition("|")[0]
    name, datatype, *_ = body.split()
    values = re.search(r"in\(([^)]*)\)", body)
    if "->" in body:
        role = "foreign_key"
    elif name.endswith("_id"):
        role = "identifier"
    elif name == "valid_from":
        role = "start_time"
    elif name == "valid_to":
        role = "end_time"
    elif values:
        role = "status" if "state" in name or "status" in name else "category"
    elif datatype == "STRING":
        role = "identifier" if name in ("imei", "serial_number", "pon_serial_number") else "name"
    elif datatype == "BOOLEAN":
        role = "flag"
    else:
        role = "measure"
    return name, {"role": role}


SETTINGS = {
    name: {"table": {"description": description,
                     **({"temporal_order": [["valid_from", "valid_to"]]} if any(c.startswith("valid_from ") for c in columns) else {})},
           "columns": dict(_column_settings(c) for c in columns)}
    for name, description, columns in TABLES
}
for _name, _columns in COLUMNS.items():
    SETTINGS.setdefault(_name, {"table": {}, "columns": {}})["columns"].update(dict(_column_settings(c) for c in _columns))

SETTINGS["network.port"]["table"]["description"] = "Modeled network-facing physical ports, with chassis and card containment and an optional fixed access function."
SETTINGS["network.ont"]["columns"]["connected_at"] = {"role": "created_at"}
SETTINGS["network.ont"]["table"]["temporal_order"].append(["valid_from", "connected_at"])

TABLE_DESCRIPTIONS = {
    "network.port": "Modeled network-facing physical ports, with chassis and card containment and an optional fixed access function.",
    "network.link": "Dated physical connectivity between ports on different access, radio, transport or compute chassis.",
}

SETTINGS.setdefault("network.customer_premises_equipment", {"table": {}, "columns": {}})["columns"]["equipment_type"] = {
    "value_weights": {"router": .55, "ont": .30, "fwa_gateway": .12, "voip_adapter": .03},
}

SNAPSHOT_STATES = [{
    "table": "network.customer_premises_equipment", "key": "customer_premises_equipment_id",
    "state": "equipment_status", "history": "service.service_equipment_history",
    "reference": "customer_premises_equipment_id", "start": "valid_from", "end": "valid_to",
    "assigned": "installed", "unassigned": ["in_warehouse"], "released": ["in_warehouse"],
}]

# The physical subtype retains inventory identity. Its current optical attachment
# comes from service dependencies after their histories have been generated.
DERIVED = {"network.ont": """
WITH snapshot AS (
 SELECT CAST({end} + INTERVAL 1 DAY AS TIMESTAMP) - INTERVAL 1 SECOND AS at
), splitters AS (
 SELECT s.*, row_number() OVER (
          PARTITION BY s.access_node_id ORDER BY s.splitter_number, s.splitter_id) AS position,
        count(*) OVER (PARTITION BY s.access_node_id) AS choices
 FROM {network.splitter} s CROSS JOIN snapshot x
 WHERE s.valid_from <= x.at AND (s.valid_to IS NULL OR x.at < s.valid_to)
), attachment AS (
 SELECT h.customer_premises_equipment_id, s.splitter_id,
        greatest(h.valid_from, b.valid_from, a.valid_from, s.valid_from) AS connected_at,
        row_number() OVER (PARTITION BY h.customer_premises_equipment_id
          ORDER BY a.valid_from DESC, b.valid_from DESC, h.valid_from DESC,
                   a.access_node_id, s.splitter_id) AS selected
 FROM {service.service_equipment_history} h CROSS JOIN snapshot x
 JOIN {service.cfs_rfs_relationship} b
   ON b.customer_facing_service_id = h.customer_facing_service_id
  AND b.valid_from <= x.at AND (b.valid_to IS NULL OR x.at < b.valid_to)
 JOIN {service.resource_access_history} a
   ON a.resource_facing_service_id = b.resource_facing_service_id
  AND a.valid_from <= x.at AND (a.valid_to IS NULL OR x.at < a.valid_to)
 JOIN splitters s ON s.access_node_id = a.access_node_id
  AND s.position = pmod(xxhash64(h.customer_premises_equipment_id), s.choices) + 1
 WHERE h.valid_from <= x.at AND (h.valid_to IS NULL OR x.at < h.valid_to)
)
SELECT e.customer_premises_equipment_id, a.splitter_id, e.serial_number AS pon_serial_number,
       4 AS ethernet_port_count,
       CASE WHEN a.splitter_id IS NOT NULL THEN greatest(e.installed_at, a.connected_at) END AS connected_at,
       e.installed_at AS valid_from, CAST(NULL AS TIMESTAMP) AS valid_to
FROM {network.customer_premises_equipment} e
LEFT JOIN attachment a ON a.customer_premises_equipment_id = e.customer_premises_equipment_id AND a.selected = 1
WHERE e.equipment_type = 'ont'
""".strip()}
