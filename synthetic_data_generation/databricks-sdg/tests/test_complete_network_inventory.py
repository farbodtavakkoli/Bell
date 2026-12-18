"""Physical containment and technology lineage of the complete reference network."""
from datetime import date
import importlib.util
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.generate import World, draft_volumes, generate
from telco_synthetic_data_framework.packs import draft_binding

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "examples/sid_telco_template/source/network_inventory.py"
loader = importlib.util.spec_from_file_location("complete_network_inventory", SOURCE)
NETWORK = importlib.util.module_from_spec(loader)
loader.loader.exec_module(NETWORK)


@pytest.fixture(scope="module")
def inventory():
    spec = json.loads((ROOT / "examples/sid_telco_template/schema_spec.json").read_text())
    binding = draft_binding(spec)
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 1, 3),
                  customers=20, history_years=6, churn_share=.035, net_growth_share=.015,
                  volumes=draft_volumes(spec, 20))
    # This 20-customer fixture has 10 concurrent fiber services. Request enough
    # inventory for the declared ONT mix and exclusive equipment coverage.
    world.volumes["network.customer_premises_equipment"]["total"] = 64
    data = generate(spec, world, binding)
    indexes = {table["name"]: {row[table["primary_key"][0]]: row for row in data[table["name"]]}
               for table in spec["tables"] if len(table["primary_key"]) == 1}
    return spec, data, indexes


def physical_site(index, equipment):
    rack = index["network.rack"][equipment["rack_id"]]
    room = index["network.room"][rack["room_id"]]
    building = index["network.building"][room["building_id"]]
    return index["network.site"][building["cell_site_id"]]


def test_exact_network_tables_are_declared_and_generated(inventory):
    spec, data, _ = inventory
    required = {"network." + name for name in (
        "site building room rack shelf slot port card equipment mobile_core_node gnb enodeb "
        "sector carrier nr_cell lte_cell sim imei msisdn olt ont dslam splitter access_node "
        "router switch interface circuit link cluster host virtual_machine container kubernetes_node"
    ).split()}
    assert required <= {table["name"] for table in spec["tables"]}
    assert all(data[name] for name in required)
    assert {name for name, *_ in NETWORK.TABLES} == required - {
        "network.site", "network.port", "network.sim", "network.msisdn", "network.access_node", "network.link"}
    for table in spec["tables"]:
        if table["name"] not in {name for name, *_ in NETWORK.TABLES}:
            continue
        rows = data[table["name"]]
        keys = [tuple(row[column] for column in table["primary_key"]) for row in rows]
        assert len(keys) == len(set(keys))
        assert all(column.get("role") for column in table["columns"])


def test_access_ports_and_chassis_share_physical_containment(inventory):
    _, data, index = inventory
    for node in data["network.access_node"]:
        equipment = index["network.equipment"][node["equipment_id"]]
        assert equipment["equipment_type"] == "multiservice_chassis"
        assert physical_site(index, equipment)["geographic_area_id"] == node["geographic_area_id"]
        assert equipment["__start"] <= node["__start"]
    for port in data["network.port"]:
        card = index["network.card"][port["card_id"]]
        slot = index["network.slot"][card["slot_id"]]
        shelf = index["network.shelf"][slot["shelf_id"]]
        assert card["card_type"] == slot["slot_type"] == "line_card"
        assert shelf["equipment_id"] == port["equipment_id"]
        equipment = index["network.equipment"][port["equipment_id"]]
        if port["access_node_id"]:
            node = index["network.access_node"][port["access_node_id"]]
            assert node["equipment_id"] == equipment["equipment_id"]
        elif equipment["equipment_type"] != "multiservice_chassis":
            assert port["access_node_id"] is None
        assert card["__start"] <= port["__start"]
    assert {row["equipment_id"] for row in data["network.port"]} == set(index["network.equipment"])
    assert {row["equipment_id"] for row in data["network.interface"]} == set(index["network.equipment"])
    for table, parent, parent_key in (
        ("network.building", "network.site", "cell_site_id"),
        ("network.room", "network.building", "building_id"),
        ("network.rack", "network.room", "room_id"),
        ("network.equipment", "network.rack", "rack_id"),
        ("network.shelf", "network.equipment", "equipment_id"),
        ("network.slot", "network.shelf", "shelf_id"),
        ("network.card", "network.slot", "slot_id"),
    ):
        for row in data[table]:
            owner = index[parent][row[parent_key]]
            assert row["__start"] == owner["__start"]
            assert row["__end"] == owner["__end"]


def test_mobile_subtypes_preserve_real_serving_cells(inventory):
    _, data, index = inventory
    for technology, table, base_table, key in (
        ("nr", "network.nr_cell", "network.gnb", "gnb_id"),
        ("lte", "network.lte_cell", "network.enodeb", "enodeb_id"),
    ):
        expected = {row["radio_cell_id"] for row in data["network.radio_cell"] if row["technology"] == technology}
        assert set(index[table]) == expected
        for subtype in data[table]:
            cell = index["network.radio_cell"][subtype["radio_cell_id"]]
            base = index[base_table][subtype[key]]
            sector = index["network.sector"][subtype["sector_id"]]
            carrier = index["network.carrier"][subtype["carrier_id"]]
            assert base["cell_site_id"] == sector["cell_site_id"] == carrier["cell_site_id"] == cell["cell_site_id"]
            assert sector["sector_number"] == cell["sector"]
            assert carrier["technology"] == cell["technology"]
            assert carrier["frequency_band"] == cell["frequency_band"]
            assert physical_site(index, index["network.equipment"][base["equipment_id"]])["cell_site_id"] == cell["cell_site_id"]
            assert subtype["__start"] == cell["__start"]
    assert all(cell["frequency_band"] != "mmwave" for cell in data["network.radio_cell"] if cell["technology"] == "lte")


def test_fixed_and_imei_subtypes_share_existing_inventory_identity(inventory):
    _, data, index = inventory
    for table, node_type in (("network.olt", "olt"), ("network.dslam", "dslam")):
        assert set(index[table]) == {row["access_node_id"] for row in data["network.access_node"] if row["node_type"] == node_type}
    assert set(index["network.ont"]) == {row["customer_premises_equipment_id"] for row in data["network.customer_premises_equipment"] if row["equipment_type"] == "ont"}
    assert set(index["network.imei"]) == set(index["network.device"])
    for identity in data["network.imei"]:
        device = index["network.device"][identity["device_id"]]
        assert identity["imei"] == device["imei"]
        assert (identity["registration_status"] == "blocked") == (device["device_status"] == "lost_stolen")
    for terminal in data["network.ont"]:
        equipment = index["network.customer_premises_equipment"][terminal["customer_premises_equipment_id"]]
        assert terminal["pon_serial_number"] == equipment["serial_number"]
        assert terminal["splitter_id"] is None  # The post-generation projection resolves current service access.


def test_every_customer_service_has_a_compatible_resource_realization_for_its_lifetime(inventory):
    _, data, index = inventory
    by_service = {}
    for relationship in data["service.cfs_rfs_relationship"]:
        by_service.setdefault(relationship["customer_facing_service_id"], []).append(relationship)
    nonempty = {identifier: service for identifier, service in index["service.customer_facing_service"].items()
                if service["end_date"] is None or service["end_date"] > service["start_date"]}
    assert set(by_service) == set(nonempty)
    for identifier, service in nonempty.items():
        relationships = by_service[identifier]
        intervals = {}
        for row in relationships:
            intervals.setdefault((row["valid_from"], row["valid_to"]), []).append(row)
        periods = sorted(intervals, key=lambda period: period[0])
        assert periods[0][0] == service["start_date"]
        assert periods[-1][1] == service["end_date"]
        assert all(left[1] == right[0] for left, right in zip(periods, periods[1:]))
        assert len({len(group) for group in intervals.values()}) == 1
        for group in intervals.values():
            assert 1 <= len(group) <= 2
            assert len({row["resource_facing_service_id"] for row in group}) == len(group)
            if len(group) == 2:
                assert index["service.service_specification"][service["service_specification_id"]]["service_type"] == "fiber_broadband"
                assert len({index["service.resource_facing_service"][row["resource_facing_service_id"]]["access_node_id"] for row in group}) == 2
        for relationship in relationships:
            resource = index["service.resource_facing_service"][relationship["resource_facing_service_id"]]
            customer_type = index["service.service_specification"][service["service_specification_id"]]["service_type"]
            resource_type = index["service.service_specification"][resource["service_specification_id"]]["service_type"]
            assert customer_type == resource_type
            assert resource["start_date"] <= relationship["valid_from"]
            assert resource["end_date"] is None or (
                relationship["valid_to"] is not None and relationship["valid_to"] <= resource["end_date"])



def test_circuit_endpoints_follow_actual_physical_links(inventory):
    _, data, index = inventory
    assert {row["transport_link_id"] for row in data["network.circuit"]} == set(index["network.link"])
    for circuit in data["network.circuit"]:
        link = index["network.link"][circuit["transport_link_id"]]
        for interface_key, port_key in (("a_interface_id", "a_resource_port_id"), ("z_interface_id", "z_resource_port_id")):
            interface = index["network.interface"][circuit[interface_key]]
            port = index["network.port"][link[port_key]]
            assert interface["resource_port_id"] == port["resource_port_id"]
            assert interface["equipment_id"] == port["equipment_id"]
            assert interface["speed_mbps"] >= circuit["capacity_mbps"]
        assert circuit["capacity_mbps"] == link["capacity_mbps"]


def test_cloud_workloads_are_hosted_on_same_site_and_fit_capacity(inventory):
    _, data, index = inventory
    for host in data["network.host"]:
        cluster = index["network.cluster"][host["cluster_id"]]
        equipment = index["network.equipment"][host["equipment_id"]]
        assert equipment["equipment_type"] == "server"
        assert physical_site(index, equipment)["cell_site_id"] == cluster["cell_site_id"]
        vms = [row for row in data["network.virtual_machine"] if row["host_id"] == host["host_id"]]
        assert sum(row["vcpu_count"] for row in vms) <= host["cpu_cores"]
        assert sum(row["memory_gb"] for row in vms) <= host["memory_gb"]
    for core in data["network.mobile_core_node"]:
        vm = index["network.virtual_machine"][core["virtual_machine_id"]]
        assert vm["workload_role"] == "packet_core"
        assert core["supported_generation"] == ("5g" if core["core_function"] in {"amf", "smf", "upf"} else "4g")
    for worker in data["network.kubernetes_node"]:
        vm = index["network.virtual_machine"][worker["virtual_machine_id"]]
        assert vm["workload_role"] == "kubernetes_worker"
        containers = [row for row in data["network.container"] if row["kubernetes_node_id"] == worker["kubernetes_node_id"]]
        assert sum(row["cpu_limit_cores"] for row in containers) <= vm["vcpu_count"]
        assert sum(row["memory_limit_mb"] for row in containers) <= vm["memory_gb"] * 1024


def test_sector_angles_follow_local_engineering_windows_and_preserve_six_sector_geometry(inventory):
    _,data,_=inventory
    by_site={}
    for sector in data['network.sector']:
        number=sector['sector_number']
        assert (number-1)*60<=sector['azimuth_degrees']<=(number-1)*60+29
        assert 2<=sector['electrical_tilt_degrees']<=10
        by_site.setdefault(sector['cell_site_id'],[]).append(sector)
    assert len({row['electrical_tilt_degrees'] for row in data['network.sector']})>1
    for sectors in by_site.values():
        ordered=sorted(sectors,key=lambda row:row['sector_number'])
        assert [row['sector_number'] for row in ordered]==list(range(1,7))
        angles=[row['azimuth_degrees'] for row in ordered]
        assert all(31<=((right-left)%360)<=89 for left,right in zip(angles,angles[1:]+angles[:1]))
    for number in range(1,7):
        assert len({row['azimuth_degrees'] for row in data['network.sector'] if row['sector_number']==number})>1


def test_optical_split_and_loss_fit_parent_olt_capability(inventory):
    from math import log10
    _,data,index=inventory
    for olt in data['network.olt']:
        assert olt['max_subscribers_per_pon']==(64 if olt['pon_technology']=='gpon' else 128)
    assert {row['split_ratio'] for row in data['network.splitter']}=={16,32,64}
    for splitter in data['network.splitter']:
        olt=index['network.olt'][splitter['access_node_id']]
        assert splitter['split_ratio']<=olt['max_subscribers_per_pon']
        ideal=10*log10(splitter['split_ratio'])
        assert ideal+.8<=splitter['insertion_loss_db']<=ideal+3.1
    for ratio in (16,32,64):
        assert len({row['insertion_loss_db'] for row in data['network.splitter'] if row['split_ratio']==ratio})>1


def test_transport_speed_tiers_and_provisioning_never_exceed_endpoints(inventory):
    _,data,index=inventory
    tiers={'multiservice_chassis':10000,'radio_baseband':25000,'router':100000,'switch':25000,'server':10000}
    assert {row['capacity_mbps'] for row in data['network.port']}=={10000,25000,100000}
    assert len({row['capacity_mbps'] for row in data['network.link']})>1
    for port in data['network.port']:
        assert port['capacity_mbps']==tiers[index['network.equipment'][port['equipment_id']]['equipment_type']]
    for interface in data['network.interface']:
        assert interface['speed_mbps']==index['network.port'][interface['resource_port_id']]['capacity_mbps']
    for link in data['network.link']:
        assert link['capacity_mbps']==min(index['network.port'][link[key]]['capacity_mbps']
                                          for key in ('a_resource_port_id','z_resource_port_id'))
    for circuit in data['network.circuit']:
        assert circuit['capacity_mbps']<=min(index['network.interface'][circuit[key]]['speed_mbps']
                                             for key in ('a_interface_id','z_interface_id'))


def test_full_sid_native_world_retains_required_values_keys_ranges_and_references(inventory):
    spec,data,_=inventory
    assert len(spec['tables'])==len(data)==199
    assert data['billing.account_credit_event']==[]
    targets={(table['name'],tuple(fk['references_columns'])) for table in spec['tables']
             for child in spec['tables'] for fk in child.get('foreign_keys',[]) if fk['references_table']==table['name']}
    indexes={(name,columns):{tuple(row.get(column) for column in columns) for row in data[name]}
             for name,columns in targets}
    for table in spec['tables']:
        rows=data[table['name']]
        primary=[tuple(row.get(column) for column in table['primary_key']) for row in rows]
        assert len(primary)==len(set(primary)),table['name']
        for row in rows:
            for column in table['columns']:
                value=row.get(column['name'])
                assert value is not None or column.get('nullable',True),(table['name'],column['name'])
                if value is None:continue
                if column.get('allowed_values'):assert value in column['allowed_values'],(table['name'],column['name'],value)
                if 'minimum' in column:assert value>=column['minimum'],(table['name'],column['name'],value)
                if 'maximum' in column:assert value<=column['maximum'],(table['name'],column['name'],value)
            for fk in table.get('foreign_keys',[]):
                value=tuple(row.get(column) for column in fk['columns'])
                if all(item is not None for item in value):
                    assert value in indexes[(fk['references_table'],tuple(fk['references_columns']))],(table['name'],fk['columns'],value)
