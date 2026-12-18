-- SID-aligned template data model for a convergent telco (mobile, home internet, voice, business).
-- Databricks Unity Catalog DDL. Run with a catalog selected: USE CATALOG <your_catalog>;
-- 16 schemas, 199 tables. Primary and foreign keys are informational (Unity Catalog);
-- allowed values and ranges are Delta CHECK constraints, added after the tables.

CREATE SCHEMA IF NOT EXISTS commercial COMMENT 'Parties, customers, accounts, products, agreements, sales and suppliers. (SID commercial foundation)';
CREATE SCHEMA IF NOT EXISTS service COMMENT 'Customer-facing and resource-facing services, dependencies, activation and quality. (SID service inventory and fulfillment)';
CREATE SCHEMA IF NOT EXISTS network COMMENT 'Mobile, fixed access, transport, premises equipment and cloud infrastructure. (Physical and logical network inventory)';
CREATE SCHEMA IF NOT EXISTS operations COMMENT 'Alarms, incidents, problems, customer contacts, risk and field execution. (Assurance, care and field operations)';
CREATE SCHEMA IF NOT EXISTS usage COMMENT 'Traceable data sessions, calls, messages, broadband demand and roaming. (Canonical usage and source records)';
CREATE SCHEMA IF NOT EXISTS charging COMMENT 'Effective tariffs, rated usage, balances and balance transactions. (Rating and prepaid ledger)';
CREATE SCHEMA IF NOT EXISTS billing COMMENT 'Bills, bill items, payment allocations, adjustments and financing. (Customer billing and payments)';
CREATE SCHEMA IF NOT EXISTS revenue_assurance COMMENT 'Rating-to-bill allocations, reconciliation results and leakage cases. (Usage and charge reconciliation)';
CREATE SCHEMA IF NOT EXISTS analytics COMMENT 'Customer, network, revenue and care summaries calculated from source records. (Derived operational reporting)';
CREATE SCHEMA IF NOT EXISTS intent COMMENT 'Targets, goals, constraints, executions and measured outcomes. (Network intent management)';
CREATE SCHEMA IF NOT EXISTS policy COMMENT 'Rules, recorded policy decisions and exceptions. (Operational decision policy)';
CREATE SCHEMA IF NOT EXISTS automation COMMENT 'Workflows, authorized actions, decisions and closed-loop evidence. (Simulated closed-loop execution)';
CREATE SCHEMA IF NOT EXISTS ai COMMENT 'Models, versions, features, inferences, predictions and recommendations. (Model and inference evidence)';
CREATE SCHEMA IF NOT EXISTS agentic COMMENT 'Agent roles, tasks, interactions, memory, decisions and handovers. (Recorded agent operations)';
CREATE SCHEMA IF NOT EXISTS knowledge COMMENT 'Sources, knowledge objects, relationships and supporting evidence. (Operational knowledge evidence)';
CREATE SCHEMA IF NOT EXISTS reference COMMENT 'Geography, sites, addresses, calendar dates and tax jurisdictions. (Shared reference data)';

CREATE TABLE IF NOT EXISTS billing.bill_cycle (
  bill_cycle_id STRING NOT NULL COMMENT 'Cycle identifier',
  cycle_day INT NOT NULL COMMENT 'Day of month bills are cut',
  frequency STRING NOT NULL COMMENT 'Frequency',
  payment_due_days INT NOT NULL COMMENT 'Days from bill date to due date',
  CONSTRAINT bill_cycle_pk PRIMARY KEY (bill_cycle_id)
)
COMMENT 'Bill cycles and their cut-off days (SID BillCycle).';

CREATE TABLE IF NOT EXISTS commercial.market_segment (
  market_segment_id STRING NOT NULL COMMENT 'Segment identifier',
  name STRING NOT NULL COMMENT 'Name',
  segment_type STRING NOT NULL COMMENT 'Type',
  description STRING COMMENT 'Description',
  CONSTRAINT market_segment_pk PRIMARY KEY (market_segment_id)
)
COMMENT 'Market segments that offerings and campaigns target (SID MarketSegment).';

CREATE TABLE IF NOT EXISTS commercial.party (
  party_id STRING NOT NULL COMMENT 'Party identifier',
  party_type STRING NOT NULL COMMENT 'Individual or organisation',
  party_name STRING NOT NULL COMMENT 'Display name',
  party_status STRING NOT NULL COMMENT 'Party status (TMF632)',
  created_at TIMESTAMP NOT NULL COMMENT 'When the party was first recorded',
  updated_at TIMESTAMP COMMENT 'Last change',
  CONSTRAINT party_pk PRIMARY KEY (party_id)
)
COMMENT 'Any person or organisation the operator deals with (SID Party).';

CREATE TABLE IF NOT EXISTS commercial.product_specification (
  product_specification_id STRING NOT NULL COMMENT 'Specification identifier',
  name STRING NOT NULL COMMENT 'Specification name',
  product_line STRING NOT NULL COMMENT 'Line of business',
  product_family STRING NOT NULL COMMENT 'Technology or commercial family used for compatible service realization and offer tiers',
  brand STRING NOT NULL COMMENT 'Brand it is sold under',
  lifecycle_status STRING NOT NULL COMMENT 'Lifecycle status (TMF620)',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT product_specification_pk PRIMARY KEY (product_specification_id)
)
COMMENT 'What a product is, independent of how it is sold (SID ProductSpecification).';

CREATE TABLE IF NOT EXISTS network.resource_specification (
  resource_specification_id STRING NOT NULL COMMENT 'Specification identifier',
  name STRING NOT NULL COMMENT 'Name, e.g. iPhone 17, XGS-PON ONT',
  resource_category STRING NOT NULL COMMENT 'Logical or physical',
  resource_type STRING NOT NULL COMMENT 'Resource type',
  model STRING COMMENT 'Model',
  manufacturer STRING COMMENT 'Maker',
  technology STRING COMMENT 'Technology',
  lifecycle_status STRING NOT NULL COMMENT 'Lifecycle status',
  CONSTRAINT resource_specification_pk PRIMARY KEY (resource_specification_id)
)
COMMENT 'Kinds of resource: SIMs, handsets, routers, cells, nodes (SID ResourceSpecification).';

CREATE TABLE IF NOT EXISTS reference.calendar_date (
  calendar_date DATE NOT NULL COMMENT 'Day',
  year INT NOT NULL COMMENT 'Year',
  quarter INT NOT NULL COMMENT 'Quarter',
  month INT NOT NULL COMMENT 'Month',
  fiscal_period STRING NOT NULL COMMENT 'Fiscal period',
  is_weekend BOOLEAN NOT NULL COMMENT 'Saturday or Sunday',
  is_holiday BOOLEAN NOT NULL COMMENT 'US federal holiday',
  CONSTRAINT calendar_date_pk PRIMARY KEY (calendar_date)
)
COMMENT 'One row per day, with fiscal periods and holidays.';

CREATE TABLE IF NOT EXISTS reference.geographic_area (
  geographic_area_id STRING NOT NULL COMMENT 'Area identifier',
  name STRING NOT NULL COMMENT 'Name',
  area_type STRING NOT NULL COMMENT 'Level',
  parent_geographic_area_id STRING COMMENT 'Area it sits in',
  state_code STRING COMMENT 'US state code',
  CONSTRAINT geographic_area_pk PRIMARY KEY (geographic_area_id),
  CONSTRAINT geographic_area_parent_geographic_area_id_fk FOREIGN KEY (parent_geographic_area_id) REFERENCES reference.geographic_area (geographic_area_id)
)
COMMENT 'Geography: country, states, markets, rate centers (SID GeographicArea).';

CREATE TABLE IF NOT EXISTS service.service_specification (
  service_specification_id STRING NOT NULL COMMENT 'Specification identifier',
  name STRING NOT NULL COMMENT 'Name, e.g. Mobile Data, Fiber Access',
  specification_type STRING NOT NULL COMMENT 'CFS or RFS specification',
  service_type STRING NOT NULL COMMENT 'Service type',
  lifecycle_status STRING NOT NULL COMMENT 'Lifecycle status',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT service_specification_pk PRIMARY KEY (service_specification_id)
)
COMMENT 'Kinds of service, customer-facing or resource-facing (SID ServiceSpecification).';

CREATE TABLE IF NOT EXISTS analytics.care_daily_kpi (
  care_daily_kpi_id STRING NOT NULL COMMENT 'Row identifier',
  kpi_date DATE NOT NULL COMMENT 'Day',
  channel STRING NOT NULL COMMENT 'Channel',
  interactions INT NOT NULL COMMENT 'Interactions',
  first_contact_resolution_rate DOUBLE COMMENT 'Resolved on first contact',
  avg_handle_seconds DOUBLE COMMENT 'Average handling time',
  tickets_opened INT NOT NULL COMMENT 'Tickets opened',
  CONSTRAINT care_daily_kpi_pk PRIMARY KEY (care_daily_kpi_id),
  CONSTRAINT care_daily_kpi_kpi_date_fk FOREIGN KEY (kpi_date) REFERENCES reference.calendar_date (calendar_date)
)
COMMENT 'Daily care KPIs by channel.';

CREATE TABLE IF NOT EXISTS analytics.network_daily_kpi (
  network_daily_kpi_id STRING NOT NULL COMMENT 'Row identifier',
  kpi_date DATE NOT NULL COMMENT 'Day',
  geographic_area_id STRING NOT NULL COMMENT 'Market',
  technology STRING NOT NULL COMMENT 'Technology',
  availability_pct DOUBLE COMMENT 'Availability',
  dropped_call_rate DOUBLE COMMENT 'Dropped call rate, for mobile',
  avg_download_mbps DOUBLE COMMENT 'Average download speed',
  incidents INT NOT NULL COMMENT 'Incidents opened',
  CONSTRAINT network_daily_kpi_pk PRIMARY KEY (network_daily_kpi_id),
  CONSTRAINT network_daily_kpi_kpi_date_fk FOREIGN KEY (kpi_date) REFERENCES reference.calendar_date (calendar_date),
  CONSTRAINT network_daily_kpi_geographic_area_id_fk FOREIGN KEY (geographic_area_id) REFERENCES reference.geographic_area (geographic_area_id)
)
COMMENT 'Daily network KPIs by market and technology.';

CREATE TABLE IF NOT EXISTS analytics.revenue_month_summary (
  revenue_month_summary_id STRING NOT NULL COMMENT 'Row identifier',
  month_start DATE NOT NULL COMMENT 'Month',
  product_line STRING NOT NULL COMMENT 'Line of business',
  geographic_area_id STRING NOT NULL COMMENT 'Market',
  billed_revenue DECIMAL(12,2) NOT NULL COMMENT 'Billed revenue',
  active_services INT NOT NULL COMMENT 'Active services',
  arpu DECIMAL(12,2) COMMENT 'Revenue per active service',
  CONSTRAINT revenue_month_summary_pk PRIMARY KEY (revenue_month_summary_id),
  CONSTRAINT revenue_month_summary_geographic_area_id_fk FOREIGN KEY (geographic_area_id) REFERENCES reference.geographic_area (geographic_area_id)
)
COMMENT 'Billed revenue and ARPU by month, product line and market.';

CREATE TABLE IF NOT EXISTS commercial.campaign (
  marketing_campaign_id STRING NOT NULL COMMENT 'Campaign identifier',
  name STRING NOT NULL COMMENT 'Name',
  campaign_type STRING NOT NULL COMMENT 'Type',
  campaign_channel STRING NOT NULL COMMENT 'Channel',
  market_segment_id STRING COMMENT 'Target segment',
  budget_amount DECIMAL(12,2) COMMENT 'Budget',
  start_date DATE NOT NULL COMMENT 'Start',
  end_date DATE COMMENT 'End',
  CONSTRAINT campaign_pk PRIMARY KEY (marketing_campaign_id),
  CONSTRAINT campaign_market_segment_id_fk FOREIGN KEY (market_segment_id) REFERENCES commercial.market_segment (market_segment_id)
)
COMMENT 'Acquisition, retention and upsell campaigns (SID MarketingCampaign).';

CREATE TABLE IF NOT EXISTS commercial.individual (
  party_id STRING NOT NULL COMMENT 'The party this person is',
  given_name STRING NOT NULL COMMENT 'First name',
  family_name STRING NOT NULL COMMENT 'Last name',
  birth_date DATE COMMENT 'Date of birth',
  preferred_language STRING COMMENT 'Preferred language',
  CONSTRAINT individual_pk PRIMARY KEY (party_id),
  CONSTRAINT individual_party_id_fk FOREIGN KEY (party_id) REFERENCES commercial.party (party_id)
)
COMMENT 'A person (SID Individual).';

CREATE TABLE IF NOT EXISTS commercial.organization (
  party_id STRING NOT NULL COMMENT 'The party this organisation is',
  legal_name STRING NOT NULL COMMENT 'Registered legal name',
  trading_name STRING COMMENT 'Name used in trade',
  organization_type STRING NOT NULL COMMENT 'Kind of organisation',
  industry_code STRING COMMENT 'NAICS industry code',
  employee_count INT COMMENT 'Approximate number of employees',
  tax_id_masked STRING COMMENT 'Masked federal tax identifier',
  CONSTRAINT organization_pk PRIMARY KEY (party_id),
  CONSTRAINT organization_party_id_fk FOREIGN KEY (party_id) REFERENCES commercial.party (party_id)
)
COMMENT 'A company, government body or other organisation (SID Organization).';

CREATE TABLE IF NOT EXISTS commercial.partner (
  partner_id STRING NOT NULL COMMENT 'Partner identifier',
  party_id STRING NOT NULL COMMENT 'The partner organisation',
  partner_type STRING NOT NULL COMMENT 'Type',
  partner_status STRING NOT NULL COMMENT 'Status',
  country_code STRING NOT NULL COMMENT 'Country (ISO 3166)',
  onboarded_date DATE NOT NULL COMMENT 'Onboarded',
  CONSTRAINT partner_pk PRIMARY KEY (partner_id),
  CONSTRAINT partner_party_id_fk FOREIGN KEY (party_id) REFERENCES commercial.party (party_id)
)
COMMENT 'Suppliers and partners: device makers, network vendors, roaming and interconnect carriers, dealers, MVNOs, contractors (SID Partner).';

CREATE TABLE IF NOT EXISTS commercial.party_consent (
  party_consent_id STRING NOT NULL COMMENT 'Consent identifier',
  party_id STRING NOT NULL COMMENT 'Party giving consent',
  consent_type STRING NOT NULL COMMENT 'What the consent covers',
  consent_status STRING NOT NULL COMMENT 'Current state',
  capture_channel STRING COMMENT 'Where it was captured',
  granted_at TIMESTAMP NOT NULL COMMENT 'When it was granted',
  withdrawn_at TIMESTAMP COMMENT 'When it was withdrawn',
  CONSTRAINT party_consent_pk PRIMARY KEY (party_consent_id),
  CONSTRAINT party_consent_party_id_fk FOREIGN KEY (party_id) REFERENCES commercial.party (party_id)
)
COMMENT 'Consents given or withdrawn by a party, including CPNI (SID PartyPrivacyAgreement).';

CREATE TABLE IF NOT EXISTS commercial.party_identification (
  party_identification_id STRING NOT NULL COMMENT 'Identification identifier',
  party_id STRING NOT NULL COMMENT 'Identified party',
  identification_type STRING NOT NULL COMMENT 'Document type',
  identification_number_masked STRING NOT NULL COMMENT 'Masked document number',
  issuing_authority STRING COMMENT 'Who issued the document',
  verified_at TIMESTAMP NOT NULL COMMENT 'When it was verified',
  expiry_date DATE COMMENT 'Document expiry',
  CONSTRAINT party_identification_pk PRIMARY KEY (party_identification_id),
  CONSTRAINT party_identification_party_id_fk FOREIGN KEY (party_id) REFERENCES commercial.party (party_id)
)
COMMENT 'Identity documents checked for a party (SID PartyIdentification).';

CREATE TABLE IF NOT EXISTS commercial.party_role (
  party_role_id STRING NOT NULL COMMENT 'Party role identifier',
  party_id STRING NOT NULL COMMENT 'The party playing the role',
  role_type STRING NOT NULL COMMENT 'Role played',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT party_role_pk PRIMARY KEY (party_role_id),
  CONSTRAINT party_role_party_id_fk FOREIGN KEY (party_id) REFERENCES commercial.party (party_id)
)
COMMENT 'A role a party plays: customer, contact, authorised user, partner contact, employee (SID PartyRole).';

CREATE TABLE IF NOT EXISTS commercial.product_offering (
  product_offering_id STRING NOT NULL COMMENT 'Offering identifier',
  product_specification_id STRING NOT NULL COMMENT 'Specification it sells',
  name STRING NOT NULL COMMENT 'Offering name, e.g. Unlimited Premium, Fiber 1 Gig',
  offering_type STRING NOT NULL COMMENT 'Kind of offering',
  payment_type STRING NOT NULL COMMENT 'How it is paid for',
  market_segment_id STRING COMMENT 'Target segment',
  is_bundle BOOLEAN NOT NULL COMMENT 'Whether it bundles other offerings',
  lifecycle_status STRING NOT NULL COMMENT 'Lifecycle status (TMF620)',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT product_offering_pk PRIMARY KEY (product_offering_id),
  CONSTRAINT product_offering_product_specification_id_fk FOREIGN KEY (product_specification_id) REFERENCES commercial.product_specification (product_specification_id),
  CONSTRAINT product_offering_market_segment_id_fk FOREIGN KEY (market_segment_id) REFERENCES commercial.market_segment (market_segment_id)
)
COMMENT 'What is sold: plans, devices, add-ons and bundles (SID ProductOffering).';

CREATE TABLE IF NOT EXISTS commercial.product_spec_characteristic (
  product_spec_characteristic_id STRING NOT NULL COMMENT 'Characteristic identifier',
  product_specification_id STRING NOT NULL COMMENT 'Specification',
  name STRING NOT NULL COMMENT 'Characteristic name, e.g. data_allowance_gb, download_mbps',
  value_type STRING NOT NULL COMMENT 'Value type',
  unit_of_measure STRING COMMENT 'Unit, e.g. GB, Mbps, months',
  is_configurable BOOLEAN NOT NULL COMMENT 'Whether the customer chooses the value',
  allowed_values STRING COMMENT 'Allowed values, comma-separated, when the list is fixed',
  CONSTRAINT product_spec_characteristic_pk PRIMARY KEY (product_spec_characteristic_id),
  CONSTRAINT product_spec_characteristic_product_specification_id_fk FOREIGN KEY (product_specification_id) REFERENCES commercial.product_specification (product_specification_id)
)
COMMENT 'Attributes a product specification defines, e.g. data allowance, speed, storage, colour (SID ProductSpecCharacteristic).';

CREATE TABLE IF NOT EXISTS commercial.product_spec_service_spec (
  product_spec_service_spec_id STRING NOT NULL COMMENT 'Link identifier',
  product_specification_id STRING NOT NULL COMMENT 'Product specification',
  service_specification_id STRING NOT NULL COMMENT 'Service specification that realises it',
  CONSTRAINT product_spec_service_spec_pk PRIMARY KEY (product_spec_service_spec_id),
  CONSTRAINT product_spec_service_spec_product_specification_id_fk FOREIGN KEY (product_specification_id) REFERENCES commercial.product_specification (product_specification_id),
  CONSTRAINT product_spec_service_spec_service_specification_id_fk FOREIGN KEY (service_specification_id) REFERENCES service.service_specification (service_specification_id)
)
COMMENT 'Which service specifications realise a product specification (SID ProductSpecification to ServiceSpecification).';

CREATE TABLE IF NOT EXISTS network.resource_spec_characteristic (
  resource_spec_characteristic_id STRING NOT NULL COMMENT 'Characteristic identifier',
  resource_specification_id STRING NOT NULL COMMENT 'Specification',
  name STRING NOT NULL COMMENT 'Characteristic name',
  value_type STRING NOT NULL COMMENT 'Value type',
  unit_of_measure STRING COMMENT 'Unit, e.g. GB, Mbps, months',
  is_configurable BOOLEAN NOT NULL COMMENT 'Whether the customer chooses the value',
  characteristic_value STRING COMMENT 'Value for this specification, when fixed',
  CONSTRAINT resource_spec_characteristic_pk PRIMARY KEY (resource_spec_characteristic_id),
  CONSTRAINT resource_spec_characteristic_resource_specification_id_fk FOREIGN KEY (resource_specification_id) REFERENCES network.resource_specification (resource_specification_id)
)
COMMENT 'Attributes a resource specification defines, e.g. supported bands, port speed, Wi-Fi standard (SID ResourceSpecCharacteristic).';

CREATE TABLE IF NOT EXISTS network.site (
  cell_site_id STRING NOT NULL COMMENT 'Site identifier',
  site_name STRING NOT NULL COMMENT 'Site name',
  geographic_area_id STRING NOT NULL COMMENT 'Market',
  latitude DECIMAL(9,6) NOT NULL COMMENT 'Latitude',
  longitude DECIMAL(9,6) NOT NULL COMMENT 'Longitude',
  site_type STRING NOT NULL COMMENT 'Site type',
  structure_ownership STRING NOT NULL COMMENT 'Who owns the structure',
  site_status STRING NOT NULL COMMENT 'Status',
  commissioned_date DATE NOT NULL COMMENT 'In service since',
  decommissioned_date DATE COMMENT 'Out of service',
  CONSTRAINT site_pk PRIMARY KEY (cell_site_id),
  CONSTRAINT site_geographic_area_id_fk FOREIGN KEY (geographic_area_id) REFERENCES reference.geographic_area (geographic_area_id)
)
COMMENT 'Mobile cell sites: towers, rooftops, small cells (SID PhysicalResource).';

CREATE TABLE IF NOT EXISTS operations.credit_risk_profile (
  party_credit_profile_id STRING NOT NULL COMMENT 'Credit profile identifier',
  party_id STRING NOT NULL COMMENT 'Party assessed',
  credit_score INT COMMENT 'Bureau score',
  credit_risk_rating STRING NOT NULL COMMENT 'Rating',
  deposit_required_amount DECIMAL(12,2) COMMENT 'Deposit required',
  assessed_at TIMESTAMP NOT NULL COMMENT 'Assessed',
  valid_until DATE COMMENT 'Valid until',
  CONSTRAINT credit_risk_profile_pk PRIMARY KEY (party_credit_profile_id),
  CONSTRAINT credit_risk_profile_party_id_fk FOREIGN KEY (party_id) REFERENCES commercial.party (party_id)
)
COMMENT 'Credit checks and risk ratings for a party (SID PartyCreditProfile).';

CREATE TABLE IF NOT EXISTS operations.incident (
  network_incident_id STRING NOT NULL COMMENT 'Incident identifier',
  incident_type STRING NOT NULL COMMENT 'Type',
  root_cause_category STRING COMMENT 'Cause',
  severity STRING NOT NULL COMMENT 'Severity',
  geographic_area_id STRING NOT NULL COMMENT 'Market',
  started_at TIMESTAMP NOT NULL COMMENT 'Started',
  resolved_at TIMESTAMP COMMENT 'Resolved',
  customers_affected INT COMMENT 'Customers affected',
  CONSTRAINT incident_pk PRIMARY KEY (network_incident_id),
  CONSTRAINT incident_geographic_area_id_fk FOREIGN KEY (geographic_area_id) REFERENCES reference.geographic_area (geographic_area_id)
)
COMMENT 'Outages and degradations in the network, with cause and scale.';

CREATE TABLE IF NOT EXISTS reference.geographic_address (
  geographic_address_id STRING NOT NULL COMMENT 'Address identifier',
  street_line1 STRING NOT NULL COMMENT 'Street',
  street_line2 STRING COMMENT 'Unit or suite',
  city STRING NOT NULL COMMENT 'City',
  state_code STRING NOT NULL COMMENT 'State',
  postal_code STRING NOT NULL COMMENT 'ZIP code',
  country_code STRING NOT NULL COMMENT 'Country',
  geographic_area_id STRING COMMENT 'Market',
  latitude DECIMAL(9,6) COMMENT 'Latitude',
  longitude DECIMAL(9,6) COMMENT 'Longitude',
  CONSTRAINT geographic_address_pk PRIMARY KEY (geographic_address_id),
  CONSTRAINT geographic_address_geographic_area_id_fk FOREIGN KEY (geographic_area_id) REFERENCES reference.geographic_area (geographic_area_id)
)
COMMENT 'Postal and service addresses (SID GeographicAddress).';

CREATE TABLE IF NOT EXISTS reference.tax_jurisdiction (
  tax_jurisdiction_id STRING NOT NULL COMMENT 'Jurisdiction identifier',
  name STRING NOT NULL COMMENT 'Name',
  jurisdiction_level STRING NOT NULL COMMENT 'Level',
  geographic_area_id STRING COMMENT 'Area covered',
  CONSTRAINT tax_jurisdiction_pk PRIMARY KEY (tax_jurisdiction_id),
  CONSTRAINT tax_jurisdiction_geographic_area_id_fk FOREIGN KEY (geographic_area_id) REFERENCES reference.geographic_area (geographic_area_id)
)
COMMENT 'Authorities that tax telecom services: federal, state, county, city.';

CREATE TABLE IF NOT EXISTS service.service_spec_characteristic (
  service_spec_characteristic_id STRING NOT NULL COMMENT 'Characteristic identifier',
  service_specification_id STRING NOT NULL COMMENT 'Specification',
  name STRING NOT NULL COMMENT 'Characteristic name',
  value_type STRING NOT NULL COMMENT 'Value type',
  unit_of_measure STRING COMMENT 'Unit, e.g. GB, Mbps, months',
  is_configurable BOOLEAN NOT NULL COMMENT 'Whether the customer chooses the value',
  CONSTRAINT service_spec_characteristic_pk PRIMARY KEY (service_spec_characteristic_id),
  CONSTRAINT service_spec_characteristic_service_specification_id_fk FOREIGN KEY (service_specification_id) REFERENCES service.service_specification (service_specification_id)
)
COMMENT 'Attributes a service specification defines, e.g. guaranteed speed, latency target, VLAN (SID ServiceSpecCharacteristic).';

CREATE TABLE IF NOT EXISTS service.service_spec_resource_spec (
  service_spec_resource_spec_id STRING NOT NULL COMMENT 'Link identifier',
  service_specification_id STRING NOT NULL COMMENT 'Service specification',
  resource_specification_id STRING NOT NULL COMMENT 'Resource specification it needs',
  CONSTRAINT service_spec_resource_spec_pk PRIMARY KEY (service_spec_resource_spec_id),
  CONSTRAINT service_spec_resource_spec_service_specification_id_fk FOREIGN KEY (service_specification_id) REFERENCES service.service_specification (service_specification_id),
  CONSTRAINT service_spec_resource_spec_resource_specification_id_fk FOREIGN KEY (resource_specification_id) REFERENCES network.resource_specification (resource_specification_id)
)
COMMENT 'Which resource specifications a service specification needs (SID ServiceSpecification to ResourceSpecification).';

CREATE TABLE IF NOT EXISTS charging.usage_tariff (
  usage_tariff_id STRING NOT NULL COMMENT 'Tariff identifier',
  product_offering_id STRING NOT NULL COMMENT 'Offering',
  usage_kind STRING NOT NULL COMMENT 'Rating category',
  unit_of_measure STRING NOT NULL COMMENT 'Quantity unit',
  monthly_allowance DOUBLE NOT NULL COMMENT 'Included quantity per product, category and calendar month',
  unit_rate DECIMAL(12,4) NOT NULL COMMENT 'Price per unit above allowance',
  sold_download_mbps DOUBLE NOT NULL COMMENT 'Advertised fixed-service speed tier',
  currency_code STRING NOT NULL COMMENT 'Currency',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT usage_tariff_pk PRIMARY KEY (usage_tariff_id),
  CONSTRAINT usage_tariff_product_offering_id_fk FOREIGN KEY (product_offering_id) REFERENCES commercial.product_offering (product_offering_id)
)
COMMENT 'Effective-dated allowance and unit price used to calculate usage charges.';

CREATE TABLE IF NOT EXISTS commercial.bundled_product_offering (
  bundled_product_offering_id STRING NOT NULL COMMENT 'Bundle component identifier',
  bundle_product_offering_id STRING NOT NULL COMMENT 'The bundle',
  component_product_offering_id STRING NOT NULL COMMENT 'An offering inside it',
  min_quantity INT NOT NULL COMMENT 'Minimum quantity',
  max_quantity INT COMMENT 'Maximum quantity',
  CONSTRAINT bundled_product_offering_pk PRIMARY KEY (bundled_product_offering_id),
  CONSTRAINT bundled_product_offering_bundle_product_offering_id_fk FOREIGN KEY (bundle_product_offering_id) REFERENCES commercial.product_offering (product_offering_id),
  CONSTRAINT bundled_product_offering_component_product_offering_id_fk FOREIGN KEY (component_product_offering_id) REFERENCES commercial.product_offering (product_offering_id)
)
COMMENT 'Which offerings a bundle contains (SID BundledProductOffering).';

CREATE TABLE IF NOT EXISTS commercial.contact_medium (
  contact_medium_id STRING NOT NULL COMMENT 'Contact medium identifier',
  party_id STRING NOT NULL COMMENT 'Party reached by this medium',
  medium_type STRING NOT NULL COMMENT 'Kind of contact',
  contact_value STRING COMMENT 'Email or phone number (masked)',
  geographic_address_id STRING COMMENT 'Postal address, for postal contacts',
  is_preferred BOOLEAN NOT NULL COMMENT 'Preferred contact of this type',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT contact_medium_pk PRIMARY KEY (contact_medium_id),
  CONSTRAINT contact_medium_party_id_fk FOREIGN KEY (party_id) REFERENCES commercial.party (party_id),
  CONSTRAINT contact_medium_geographic_address_id_fk FOREIGN KEY (geographic_address_id) REFERENCES reference.geographic_address (geographic_address_id)
)
COMMENT 'How to reach a party: email, phone, postal address (SID ContactMedium).';

CREATE TABLE IF NOT EXISTS commercial.customer (
  customer_id STRING NOT NULL COMMENT 'Customer identifier',
  party_role_id STRING NOT NULL COMMENT 'The customer role (the party is reached through it)',
  customer_segment STRING NOT NULL COMMENT 'Segment',
  customer_status STRING NOT NULL COMMENT 'Lifecycle status',
  customer_since DATE NOT NULL COMMENT 'Date the customer relationship began',
  home_geographic_area_id STRING COMMENT 'Home market',
  closed_at TIMESTAMP COMMENT 'Actual closure of the whole customer relationship, not cancellation of one owned product or service',
  CONSTRAINT customer_pk PRIMARY KEY (customer_id),
  CONSTRAINT customer_party_role_id_fk FOREIGN KEY (party_role_id) REFERENCES commercial.party_role (party_role_id),
  CONSTRAINT customer_home_geographic_area_id_fk FOREIGN KEY (home_geographic_area_id) REFERENCES reference.geographic_area (geographic_area_id)
)
COMMENT 'A party in the customer role (SID Customer).';

CREATE TABLE IF NOT EXISTS commercial.equipment_purchase_order (
  equipment_purchase_order_id STRING NOT NULL COMMENT 'Purchase order identifier',
  partner_id STRING NOT NULL COMMENT 'Vendor',
  resource_specification_id STRING NOT NULL COMMENT 'What was ordered',
  quantity INT NOT NULL COMMENT 'Quantity',
  unit_cost DECIMAL(12,2) NOT NULL COMMENT 'Unit cost',
  order_status STRING NOT NULL COMMENT 'Status',
  ordered_at TIMESTAMP NOT NULL COMMENT 'Ordered',
  expected_delivery_date DATE COMMENT 'Expected',
  delivered_at TIMESTAMP COMMENT 'Delivered',
  CONSTRAINT equipment_purchase_order_pk PRIMARY KEY (equipment_purchase_order_id),
  CONSTRAINT equipment_purchase_order_partner_id_fk FOREIGN KEY (partner_id) REFERENCES commercial.partner (partner_id),
  CONSTRAINT equipment_purchase_order_resource_specification_id_fk FOREIGN KEY (resource_specification_id) REFERENCES network.resource_specification (resource_specification_id)
)
COMMENT 'Orders for devices and network equipment from vendors.';

CREATE TABLE IF NOT EXISTS commercial.product_offering_price (
  product_offering_price_id STRING NOT NULL COMMENT 'Price identifier',
  product_offering_id STRING NOT NULL COMMENT 'Offering',
  price_type STRING NOT NULL COMMENT 'Kind of price',
  recurring_period STRING COMMENT 'Period of a recurring price',
  unit_of_measure STRING COMMENT 'Unit of a usage price',
  amount DECIMAL(12,2) NOT NULL COMMENT 'Price',
  currency_code STRING NOT NULL COMMENT 'Currency',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT product_offering_price_pk PRIMARY KEY (product_offering_price_id),
  CONSTRAINT product_offering_price_product_offering_id_fk FOREIGN KEY (product_offering_id) REFERENCES commercial.product_offering (product_offering_id)
)
COMMENT 'Prices of an offering: recurring, one-time, usage and installment (SID ProductOfferingPrice).';

CREATE TABLE IF NOT EXISTS commercial.promotion (
  promotion_id STRING NOT NULL COMMENT 'Promotion identifier',
  name STRING NOT NULL COMMENT 'Name',
  promotion_type STRING NOT NULL COMMENT 'Type',
  marketing_campaign_id STRING COMMENT 'Campaign',
  product_offering_id STRING COMMENT 'Offering it applies to',
  discount_amount DECIMAL(12,2) COMMENT 'Amount off',
  discount_pct DECIMAL(5,2) COMMENT 'Percentage off',
  duration_months INT COMMENT 'Months it lasts',
  valid_from DATE NOT NULL COMMENT 'On offer from',
  valid_to DATE COMMENT 'On offer to',
  CONSTRAINT promotion_pk PRIMARY KEY (promotion_id),
  CONSTRAINT promotion_marketing_campaign_id_fk FOREIGN KEY (marketing_campaign_id) REFERENCES commercial.campaign (marketing_campaign_id),
  CONSTRAINT promotion_product_offering_id_fk FOREIGN KEY (product_offering_id) REFERENCES commercial.product_offering (product_offering_id)
)
COMMENT 'Discounts, device credits, trade-ins and free months (SID Promotion; TMF671).';

CREATE TABLE IF NOT EXISTS commercial.sales_channel (
  sales_channel_id STRING NOT NULL COMMENT 'Channel identifier',
  name STRING NOT NULL COMMENT 'Name',
  channel_type STRING NOT NULL COMMENT 'Type',
  partner_id STRING COMMENT 'Dealer or retailer, when a partner',
  geographic_area_id STRING COMMENT 'Market served',
  CONSTRAINT sales_channel_pk PRIMARY KEY (sales_channel_id),
  CONSTRAINT sales_channel_partner_id_fk FOREIGN KEY (partner_id) REFERENCES commercial.partner (partner_id),
  CONSTRAINT sales_channel_geographic_area_id_fk FOREIGN KEY (geographic_area_id) REFERENCES reference.geographic_area (geographic_area_id)
)
COMMENT 'Where products are sold: stores, dealers, online, telesales, business sales (SID SalesChannel).';

CREATE TABLE IF NOT EXISTS commercial.settlement_account (
  settlement_account_id STRING NOT NULL COMMENT 'Settlement account identifier',
  partner_id STRING NOT NULL COMMENT 'Partner',
  account_name STRING NOT NULL COMMENT 'Account name',
  settlement_currency STRING NOT NULL COMMENT 'Settlement currency',
  payment_terms_days INT NOT NULL COMMENT 'Days to settle',
  account_status STRING NOT NULL COMMENT 'Status',
  valid_from TIMESTAMP NOT NULL COMMENT 'Account effective from this instant',
  valid_to TIMESTAMP COMMENT 'Account effective through this instant; null while ongoing',
  CONSTRAINT settlement_account_pk PRIMARY KEY (settlement_account_id),
  CONSTRAINT settlement_account_partner_id_fk FOREIGN KEY (partner_id) REFERENCES commercial.partner (partner_id)
)
COMMENT 'Accounts partners are settled through: roaming, interconnect, dealer commissions (SID PartyAccount: SettlementAccount; TMF666).';

CREATE TABLE IF NOT EXISTS network.building (
  building_id STRING NOT NULL COMMENT 'Building identifier',
  cell_site_id STRING NOT NULL COMMENT 'Site containing the building',
  building_name STRING NOT NULL COMMENT 'Building name',
  building_type STRING NOT NULL COMMENT 'Physical enclosure type',
  floor_count INT NOT NULL COMMENT 'Number of floors',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT building_pk PRIMARY KEY (building_id),
  CONSTRAINT building_cell_site_id_fk FOREIGN KEY (cell_site_id) REFERENCES network.site (cell_site_id)
)
COMMENT 'An equipment shelter, exchange or building at a network site.';

CREATE TABLE IF NOT EXISTS network.carrier (
  carrier_id STRING NOT NULL COMMENT 'Carrier identifier',
  cell_site_id STRING NOT NULL COMMENT 'Radio site',
  technology STRING NOT NULL COMMENT 'Air interface',
  frequency_band STRING NOT NULL COMMENT 'Frequency band class',
  center_frequency_mhz DOUBLE NOT NULL COMMENT 'Nominal carrier center frequency',
  bandwidth_mhz INT NOT NULL COMMENT 'Channel bandwidth',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT carrier_pk PRIMARY KEY (carrier_id),
  CONSTRAINT carrier_cell_site_id_fk FOREIGN KEY (cell_site_id) REFERENCES network.site (cell_site_id)
)
COMMENT 'A deployed radio technology and frequency-band carrier at a site.';

CREATE TABLE IF NOT EXISTS network.cluster (
  cluster_id STRING NOT NULL COMMENT 'Compute cluster identifier',
  cell_site_id STRING NOT NULL COMMENT 'Hosting network site',
  cluster_name STRING NOT NULL COMMENT 'Compute cluster name',
  cluster_type STRING NOT NULL COMMENT 'Deployment tier',
  orchestrator STRING NOT NULL COMMENT 'Workload orchestration platform',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT cluster_pk PRIMARY KEY (cluster_id),
  CONSTRAINT cluster_cell_site_id_fk FOREIGN KEY (cell_site_id) REFERENCES network.site (cell_site_id)
)
COMMENT 'A compute cluster supporting packet core and network applications at a network site.';

CREATE TABLE IF NOT EXISTS network.customer_premises_equipment (
  customer_premises_equipment_id STRING NOT NULL COMMENT 'Equipment identifier',
  resource_specification_id STRING NOT NULL COMMENT 'Make and model',
  serial_number STRING NOT NULL COMMENT 'Serial number',
  equipment_type STRING NOT NULL COMMENT 'Type',
  geographic_address_id STRING COMMENT 'Installed at',
  equipment_status STRING NOT NULL COMMENT 'Status',
  installed_at TIMESTAMP COMMENT 'Installed',
  CONSTRAINT customer_premises_equipment_pk PRIMARY KEY (customer_premises_equipment_id),
  CONSTRAINT customer_premises_equipment_resource_specification_id_fk FOREIGN KEY (resource_specification_id) REFERENCES network.resource_specification (resource_specification_id),
  CONSTRAINT customer_premises_equipment_geographic_address_id_fk FOREIGN KEY (geographic_address_id) REFERENCES reference.geographic_address (geographic_address_id)
)
COMMENT 'Equipment at the customer''s premises: ONTs, routers, 5G gateways (SID PhysicalResource).';

CREATE TABLE IF NOT EXISTS network.radio_cell (
  radio_cell_id STRING NOT NULL COMMENT 'Cell identifier',
  cell_site_id STRING NOT NULL COMMENT 'Site',
  technology STRING NOT NULL COMMENT '4G LTE or 5G NR',
  frequency_band STRING NOT NULL COMMENT 'Band',
  sector INT NOT NULL COMMENT 'Sector',
  max_capacity_mbps INT COMMENT 'Capacity',
  administrative_state STRING NOT NULL COMMENT 'Administrative state (X.731)',
  operational_state STRING NOT NULL COMMENT 'Operational state (X.731)',
  in_service_date DATE NOT NULL COMMENT 'In service since',
  CONSTRAINT radio_cell_pk PRIMARY KEY (radio_cell_id),
  CONSTRAINT radio_cell_cell_site_id_fk FOREIGN KEY (cell_site_id) REFERENCES network.site (cell_site_id)
)
COMMENT 'Radio cells (sectors) on a site, by technology and band (SID PhysicalResource).';

CREATE TABLE IF NOT EXISTS network.sector (
  sector_id STRING NOT NULL COMMENT 'Sector identifier',
  cell_site_id STRING NOT NULL COMMENT 'Radio site',
  sector_number INT NOT NULL COMMENT 'Sector number used by the generic radio inventory',
  azimuth_degrees INT NOT NULL COMMENT 'Antenna azimuth',
  electrical_tilt_degrees DOUBLE NOT NULL COMMENT 'Electrical downtilt',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT sector_pk PRIMARY KEY (sector_id),
  CONSTRAINT sector_cell_site_id_fk FOREIGN KEY (cell_site_id) REFERENCES network.site (cell_site_id)
)
COMMENT 'A directional radio sector shared by LTE and NR cells on one site.';

CREATE TABLE IF NOT EXISTS operations.major_incident (
  major_incident_id STRING NOT NULL COMMENT 'Major-incident management identifier',
  network_incident_id STRING NOT NULL COMMENT 'Managed network incident',
  major_incident_status STRING NOT NULL COMMENT 'Response state',
  declared_at TIMESTAMP NOT NULL COMMENT 'Incident declared major',
  resolved_at TIMESTAMP COMMENT 'Incident resolved',
  customers_affected INT NOT NULL COMMENT 'Source impact estimate',
  communications_priority STRING NOT NULL COMMENT 'Operational communication priority',
  CONSTRAINT major_incident_pk PRIMARY KEY (major_incident_id),
  CONSTRAINT major_incident_network_incident_id_fk FOREIGN KEY (network_incident_id) REFERENCES operations.incident (network_incident_id)
)
COMMENT 'Major-incident management overlay for severity-one/two incidents and large customer-impact events.';

CREATE TABLE IF NOT EXISTS operations.root_cause (
  root_cause_id STRING NOT NULL COMMENT 'Root-cause assessment identifier',
  network_incident_id STRING NOT NULL COMMENT 'Incident investigated',
  root_cause_category STRING NOT NULL COMMENT 'Recorded cause category',
  assessment_status STRING NOT NULL COMMENT 'Confirmation follows incident resolution',
  identified_at TIMESTAMP NOT NULL COMMENT 'Assessment event time',
  evidence_reference STRING NOT NULL COMMENT 'Source record supporting the assessment',
  CONSTRAINT root_cause_pk PRIMARY KEY (root_cause_id),
  CONSTRAINT root_cause_network_incident_id_fk FOREIGN KEY (network_incident_id) REFERENCES operations.incident (network_incident_id)
)
COMMENT 'Root-cause assessments retaining incident category and the date evidence became available.';

CREATE TABLE IF NOT EXISTS operations.technician (
  technician_id STRING NOT NULL COMMENT 'Technician identifier',
  party_role_id STRING NOT NULL COMMENT 'Employee role',
  employment_type STRING NOT NULL COMMENT 'Employee or contractor',
  contractor_partner_id STRING COMMENT 'Contracting company',
  home_geographic_area_id STRING NOT NULL COMMENT 'Market covered',
  primary_skill STRING NOT NULL COMMENT 'Main skill',
  technician_status STRING NOT NULL COMMENT 'Status',
  CONSTRAINT technician_pk PRIMARY KEY (technician_id),
  CONSTRAINT technician_party_role_id_fk FOREIGN KEY (party_role_id) REFERENCES commercial.party_role (party_role_id),
  CONSTRAINT technician_contractor_partner_id_fk FOREIGN KEY (contractor_partner_id) REFERENCES commercial.partner (partner_id),
  CONSTRAINT technician_home_geographic_area_id_fk FOREIGN KEY (home_geographic_area_id) REFERENCES reference.geographic_area (geographic_area_id)
)
COMMENT 'Field technicians, employees or contractors (SID WorkforceEmployee).';

CREATE TABLE IF NOT EXISTS reference.geographic_site (
  geographic_site_id STRING NOT NULL COMMENT 'Site identifier',
  geographic_address_id STRING NOT NULL COMMENT 'Address',
  site_type STRING NOT NULL COMMENT 'Type',
  living_units INT COMMENT 'Units at the site',
  serviceability_status STRING NOT NULL COMMENT 'Fiber build stage at the site',
  fiber_passed_date DATE COMMENT 'When fiber passed the site',
  fiber_serviceable_date DATE COMMENT 'When the site could first order fiber',
  CONSTRAINT geographic_site_pk PRIMARY KEY (geographic_site_id),
  CONSTRAINT geographic_site_geographic_address_id_fk FOREIGN KEY (geographic_address_id) REFERENCES reference.geographic_address (geographic_address_id)
)
COMMENT 'Premises: homes, apartment buildings, business sites, and whether fiber passes them (SID GeographicSite).';

CREATE TABLE IF NOT EXISTS service.service_qualification (
  service_qualification_id STRING NOT NULL COMMENT 'Qualification identifier',
  geographic_address_id STRING NOT NULL COMMENT 'Address checked',
  party_id STRING COMMENT 'Who asked',
  service_specification_id STRING NOT NULL COMMENT 'Service checked',
  qualification_result STRING NOT NULL COMMENT 'Result (TMF645)',
  max_download_mbps INT COMMENT 'Best available download speed',
  checked_at TIMESTAMP NOT NULL COMMENT 'When it was checked',
  product_specification_id STRING NOT NULL COMMENT 'Product specification requested at the address',
  product_offering_id STRING NOT NULL COMMENT 'Fixed-service offering requested at the address',
  product_spec_service_spec_id STRING NOT NULL COMMENT 'Catalog realization connecting the requested product and service specifications',
  CONSTRAINT service_qualification_pk PRIMARY KEY (service_qualification_id),
  CONSTRAINT service_qualification_geographic_address_id_fk FOREIGN KEY (geographic_address_id) REFERENCES reference.geographic_address (geographic_address_id),
  CONSTRAINT service_qualification_party_id_fk FOREIGN KEY (party_id) REFERENCES commercial.party (party_id),
  CONSTRAINT service_qualification_service_specification_id_fk FOREIGN KEY (service_specification_id) REFERENCES service.service_specification (service_specification_id),
  CONSTRAINT service_qualification_product_specification_id_fk FOREIGN KEY (product_specification_id) REFERENCES commercial.product_specification (product_specification_id),
  CONSTRAINT service_qualification_product_offering_id_fk FOREIGN KEY (product_offering_id) REFERENCES commercial.product_offering (product_offering_id),
  CONSTRAINT service_qualification_product_spec_service_spec_id_fk FOREIGN KEY (product_spec_service_spec_id) REFERENCES commercial.product_spec_service_spec (product_spec_service_spec_id)
)
COMMENT 'Whether an address can get a fixed service, and at what speed (SID ServiceQualification; TMF645).';

CREATE TABLE IF NOT EXISTS analytics.customer_month_summary (
  customer_id STRING NOT NULL COMMENT 'Customer',
  month_start DATE NOT NULL COMMENT 'Month',
  mobile_lines INT NOT NULL COMMENT 'Active mobile lines',
  fixed_services INT NOT NULL COMMENT 'Active fixed services',
  billed_amount DECIMAL(12,2) NOT NULL COMMENT 'Billed in the month',
  paid_amount DECIMAL(12,2) NOT NULL COMMENT 'Paid in the month',
  interactions INT NOT NULL COMMENT 'Care contacts',
  latest_nps INT COMMENT 'Latest NPS score',
  CONSTRAINT customer_month_summary_pk PRIMARY KEY (customer_id, month_start),
  CONSTRAINT customer_month_summary_customer_id_fk FOREIGN KEY (customer_id) REFERENCES commercial.customer (customer_id)
)
COMMENT 'One row per customer per month: lines, revenue, payments, contacts.';

CREATE TABLE IF NOT EXISTS commercial.agreement (
  agreement_id STRING NOT NULL COMMENT 'Agreement identifier',
  party_id STRING NOT NULL COMMENT 'Counterparty',
  customer_id STRING COMMENT 'Customer it covers',
  agreement_type STRING NOT NULL COMMENT 'Type',
  agreement_status STRING NOT NULL COMMENT 'Status',
  signed_date DATE COMMENT 'Signed',
  start_date DATE NOT NULL COMMENT 'Starts',
  end_date DATE COMMENT 'Ends',
  term_months INT COMMENT 'Term',
  auto_renew BOOLEAN NOT NULL COMMENT 'Renews automatically',
  current_term_start_date DATE COMMENT 'Start of the known current contractual term',
  scheduled_end_date DATE COMMENT 'Last covered date of the known current term, before renewal or expiry',
  CONSTRAINT agreement_pk PRIMARY KEY (agreement_id),
  CONSTRAINT agreement_party_id_fk FOREIGN KEY (party_id) REFERENCES commercial.party (party_id),
  CONSTRAINT agreement_customer_id_fk FOREIGN KEY (customer_id) REFERENCES commercial.customer (customer_id)
)
COMMENT 'Contracts with customers: consumer terms, business master agreements, government contracts (SID Agreement).';

CREATE TABLE IF NOT EXISTS commercial.customer_account (
  customer_account_id STRING NOT NULL COMMENT 'Customer account identifier',
  customer_id STRING NOT NULL COMMENT 'Owning customer',
  account_name STRING NOT NULL COMMENT 'Account name',
  account_type STRING NOT NULL COMMENT 'Account type',
  account_status STRING NOT NULL COMMENT 'Status',
  opened_at TIMESTAMP NOT NULL COMMENT 'Opened',
  closed_at TIMESTAMP COMMENT 'Closed',
  CONSTRAINT customer_account_pk PRIMARY KEY (customer_account_id),
  CONSTRAINT customer_account_customer_id_fk FOREIGN KEY (customer_id) REFERENCES commercial.customer (customer_id)
)
COMMENT 'An account a customer holds products under (SID CustomerAccount).';

CREATE TABLE IF NOT EXISTS commercial.lead (
  lead_id STRING NOT NULL COMMENT 'Sales lead identifier',
  party_id STRING NOT NULL COMMENT 'Prospect or existing customer party',
  customer_id STRING COMMENT 'Existing customer for a cross-sell lead',
  sales_channel_id STRING COMMENT 'Channel of the earliest quote',
  lead_type STRING NOT NULL COMMENT 'Prospect acquisition or existing-customer opportunity',
  lead_status STRING NOT NULL COMMENT 'Current funnel state',
  created_at TIMESTAMP NOT NULL COMMENT 'Lead created before its first quote',
  qualified_at TIMESTAMP COMMENT 'Earliest quote supporting qualification',
  source_system STRING NOT NULL COMMENT 'System holding the sales lead',
  CONSTRAINT lead_pk PRIMARY KEY (lead_id),
  CONSTRAINT lead_party_id_fk FOREIGN KEY (party_id) REFERENCES commercial.party (party_id),
  CONSTRAINT lead_customer_id_fk FOREIGN KEY (customer_id) REFERENCES commercial.customer (customer_id),
  CONSTRAINT lead_sales_channel_id_fk FOREIGN KEY (sales_channel_id) REFERENCES commercial.sales_channel (sales_channel_id)
)
COMMENT 'A party-level sales lead with quote and customer lineage, including unquoted cross-sell leads.';

CREATE TABLE IF NOT EXISTS commercial.partner_agreement (
  partner_agreement_id STRING NOT NULL COMMENT 'Agreement identifier',
  partner_id STRING NOT NULL COMMENT 'Partner',
  agreement_type STRING NOT NULL COMMENT 'Type',
  settlement_currency STRING NOT NULL COMMENT 'Settlement currency',
  start_date DATE NOT NULL COMMENT 'Start',
  end_date DATE COMMENT 'End',
  settlement_account_id STRING NOT NULL COMMENT 'Account designated by the partner agreement',
  CONSTRAINT partner_agreement_pk PRIMARY KEY (partner_agreement_id),
  CONSTRAINT partner_agreement_partner_id_fk FOREIGN KEY (partner_id) REFERENCES commercial.partner (partner_id),
  CONSTRAINT partner_agreement_settlement_account_id_fk FOREIGN KEY (settlement_account_id) REFERENCES commercial.settlement_account (settlement_account_id)
)
COMMENT 'Agreements with partners: roaming, interconnect, dealer commission, supply, MVNO (SID PartnershipAgreement).';

CREATE TABLE IF NOT EXISTS commercial.quote (
  quote_id STRING NOT NULL COMMENT 'Quote identifier',
  party_id STRING NOT NULL COMMENT 'Prospect or customer',
  sales_channel_id STRING NOT NULL COMMENT 'Channel',
  quote_status STRING NOT NULL COMMENT 'Quote state (TMF648)',
  total_monthly_amount DECIMAL(12,2) COMMENT 'Monthly total',
  total_one_time_amount DECIMAL(12,2) COMMENT 'One-time total',
  created_at TIMESTAMP NOT NULL COMMENT 'Created',
  valid_until DATE COMMENT 'Expires',
  proposed_product_offering_id STRING COMMENT 'Proposed catalog offering, absent on event-backed accepted quotes',
  proposed_quantity INT COMMENT 'Number of lines, sites or circuits proposed',
  proposed_quantity_unit STRING COMMENT 'What one proposed quantity represents',
  proposed_unit_monthly_amount DECIMAL(12,2) COMMENT 'Public catalog price per proposed unit, normalized to one month',
  proposed_unit_one_time_amount DECIMAL(12,2) COMMENT 'Public catalog one-time charge per proposed unit, zero when absent',
  CONSTRAINT quote_pk PRIMARY KEY (quote_id),
  CONSTRAINT quote_party_id_fk FOREIGN KEY (party_id) REFERENCES commercial.party (party_id),
  CONSTRAINT quote_sales_channel_id_fk FOREIGN KEY (sales_channel_id) REFERENCES commercial.sales_channel (sales_channel_id),
  CONSTRAINT quote_proposed_product_offering_id_fk FOREIGN KEY (proposed_product_offering_id) REFERENCES commercial.product_offering (product_offering_id)
)
COMMENT 'Quotes for business and consumer sales (SID Quote; TMF648).';

CREATE TABLE IF NOT EXISTS network.radio_cell_performance_daily (
  radio_cell_id STRING NOT NULL COMMENT 'Cell',
  measure_date DATE NOT NULL COMMENT 'Day',
  traffic_gb DOUBLE NOT NULL COMMENT 'Data carried',
  voice_minutes DOUBLE COMMENT 'Voice minutes carried',
  peak_prb_utilization_pct DOUBLE COMMENT 'Busiest-hour radio resource use',
  availability_pct DOUBLE COMMENT 'Availability',
  dropped_call_rate DOUBLE COMMENT 'Dropped calls per call',
  avg_user_throughput_mbps DOUBLE COMMENT 'Average user download speed',
  CONSTRAINT radio_cell_performance_daily_pk PRIMARY KEY (radio_cell_id, measure_date),
  CONSTRAINT radio_cell_performance_daily_radio_cell_id_fk FOREIGN KEY (radio_cell_id) REFERENCES network.radio_cell (radio_cell_id)
)
CLUSTER BY (measure_date, radio_cell_id)
COMMENT 'Daily performance of each radio cell (SID ResourcePerformance).';

CREATE TABLE IF NOT EXISTS network.room (
  room_id STRING NOT NULL COMMENT 'Room identifier',
  building_id STRING NOT NULL COMMENT 'Containing building',
  room_name STRING NOT NULL COMMENT 'Room label',
  room_type STRING NOT NULL COMMENT 'Room use',
  floor_number INT NOT NULL COMMENT 'Floor containing the room',
  cooling_capacity_kw DOUBLE NOT NULL COMMENT 'Installed cooling capacity',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT room_pk PRIMARY KEY (room_id),
  CONSTRAINT room_building_id_fk FOREIGN KEY (building_id) REFERENCES network.building (building_id)
)
COMMENT 'A conditioned equipment room inside a network building.';

CREATE TABLE IF NOT EXISTS operations.problem (
  problem_id STRING NOT NULL COMMENT 'Problem-management identifier',
  network_incident_id STRING NOT NULL COMMENT 'Incident triggering investigation',
  major_incident_id STRING COMMENT 'Major response process, when applicable',
  root_cause_id STRING NOT NULL COMMENT 'Current cause assessment',
  problem_status STRING NOT NULL COMMENT 'Investigation state',
  opened_at TIMESTAMP NOT NULL COMMENT 'Investigation opened',
  resolved_at TIMESTAMP COMMENT 'Network recovery recorded',
  permanent_fix_required BOOLEAN NOT NULL COMMENT 'Equipment, software or fiber defects require follow-up',
  CONSTRAINT problem_pk PRIMARY KEY (problem_id),
  CONSTRAINT problem_network_incident_id_fk FOREIGN KEY (network_incident_id) REFERENCES operations.incident (network_incident_id),
  CONSTRAINT problem_major_incident_id_fk FOREIGN KEY (major_incident_id) REFERENCES operations.major_incident (major_incident_id),
  CONSTRAINT problem_root_cause_id_fk FOREIGN KEY (root_cause_id) REFERENCES operations.root_cause (root_cause_id)
)
COMMENT 'Problem-management investigation tied to incident and explicit root-cause evidence.';

CREATE TABLE IF NOT EXISTS commercial.account_relationship (
  account_relationship_id STRING NOT NULL COMMENT 'Relationship identifier',
  parent_customer_account_id STRING NOT NULL COMMENT 'Parent account',
  child_customer_account_id STRING NOT NULL COMMENT 'Child account',
  relationship_type STRING NOT NULL COMMENT 'Kind of relationship',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT account_relationship_pk PRIMARY KEY (account_relationship_id),
  CONSTRAINT account_relationship_parent_customer_account_id_fk FOREIGN KEY (parent_customer_account_id) REFERENCES commercial.customer_account (customer_account_id),
  CONSTRAINT account_relationship_child_customer_account_id_fk FOREIGN KEY (child_customer_account_id) REFERENCES commercial.customer_account (customer_account_id)
)
COMMENT 'Hierarchies between business accounts: parent, bill-to, pays-for.';

CREATE TABLE IF NOT EXISTS commercial.agreement_item (
  agreement_item_id STRING NOT NULL COMMENT 'Item identifier',
  agreement_id STRING NOT NULL COMMENT 'Agreement',
  product_offering_id STRING NOT NULL COMMENT 'Offering covered',
  promotion_id STRING COMMENT 'Promotion written into the agreement',
  committed_quantity INT COMMENT 'Committed lines or circuits',
  committed_monthly_amount DECIMAL(12,2) COMMENT 'Committed monthly spend',
  discount_pct DECIMAL(5,2) COMMENT 'Contracted discount',
  CONSTRAINT agreement_item_pk PRIMARY KEY (agreement_item_id),
  CONSTRAINT agreement_item_agreement_id_fk FOREIGN KEY (agreement_id) REFERENCES commercial.agreement (agreement_id),
  CONSTRAINT agreement_item_product_offering_id_fk FOREIGN KEY (product_offering_id) REFERENCES commercial.product_offering (product_offering_id),
  CONSTRAINT agreement_item_promotion_id_fk FOREIGN KEY (promotion_id) REFERENCES commercial.promotion (promotion_id)
)
COMMENT 'What an agreement commits to: offerings, quantities, discounts (SID AgreementItem).';

CREATE TABLE IF NOT EXISTS commercial.billing_account (
  billing_account_id STRING NOT NULL COMMENT 'Billing account identifier',
  customer_account_id STRING NOT NULL COMMENT 'Customer account it bills',
  bill_cycle_id STRING NOT NULL COMMENT 'Bill cycle',
  billing_address_id STRING COMMENT 'Billing address',
  payment_method STRING NOT NULL COMMENT 'Default payment method',
  bill_delivery_method STRING NOT NULL COMMENT 'How bills are delivered',
  credit_limit DECIMAL(12,2) COMMENT 'Credit limit',
  currency_code STRING NOT NULL COMMENT 'Billing currency',
  account_status STRING NOT NULL COMMENT 'Status',
  opened_at TIMESTAMP NOT NULL COMMENT 'Opened',
  closed_at TIMESTAMP COMMENT 'Closed',
  available_credit_balance DECIMAL(12,2) COMMENT 'Remaining explicitly posted noncash credit available for future bills',
  CONSTRAINT billing_account_pk PRIMARY KEY (billing_account_id),
  CONSTRAINT billing_account_customer_account_id_fk FOREIGN KEY (customer_account_id) REFERENCES commercial.customer_account (customer_account_id),
  CONSTRAINT billing_account_bill_cycle_id_fk FOREIGN KEY (bill_cycle_id) REFERENCES billing.bill_cycle (bill_cycle_id),
  CONSTRAINT billing_account_billing_address_id_fk FOREIGN KEY (billing_address_id) REFERENCES reference.geographic_address (geographic_address_id)
)
COMMENT 'The account bills are issued to and paid from (SID BillingAccount).';

CREATE TABLE IF NOT EXISTS commercial.customer_account_status_history (
  status_change_id STRING NOT NULL COMMENT 'Change identifier',
  customer_account_id STRING NOT NULL COMMENT 'Account',
  previous_status STRING COMMENT 'Status before',
  new_status STRING NOT NULL COMMENT 'Status after',
  reason_code STRING NOT NULL COMMENT 'Reason',
  changed_at TIMESTAMP NOT NULL COMMENT 'When it changed',
  CONSTRAINT customer_account_status_history_pk PRIMARY KEY (status_change_id),
  CONSTRAINT customer_account_status_history_customer_account_id_fk FOREIGN KEY (customer_account_id) REFERENCES commercial.customer_account (customer_account_id)
)
COMMENT 'Every status change of a customer account, with its reason.';

CREATE TABLE IF NOT EXISTS commercial.partner_settlement (
  partner_settlement_id STRING NOT NULL COMMENT 'Settlement identifier',
  partner_agreement_id STRING NOT NULL COMMENT 'Agreement',
  settlement_account_id STRING NOT NULL COMMENT 'Account settled through',
  period_start DATE NOT NULL COMMENT 'Period start',
  period_end DATE NOT NULL COMMENT 'Period end',
  direction STRING NOT NULL COMMENT 'Owed to or by the partner',
  amount DECIMAL(12,2) NOT NULL COMMENT 'Amount',
  settlement_status STRING NOT NULL COMMENT 'Status',
  CONSTRAINT partner_settlement_pk PRIMARY KEY (partner_settlement_id),
  CONSTRAINT partner_settlement_partner_agreement_id_fk FOREIGN KEY (partner_agreement_id) REFERENCES commercial.partner_agreement (partner_agreement_id),
  CONSTRAINT partner_settlement_settlement_account_id_fk FOREIGN KEY (settlement_account_id) REFERENCES commercial.settlement_account (settlement_account_id)
)
COMMENT 'Amounts settled with partners per period (SID Settlement).';

CREATE TABLE IF NOT EXISTS network.rack (
  rack_id STRING NOT NULL COMMENT 'Rack identifier',
  room_id STRING NOT NULL COMMENT 'Containing equipment room',
  rack_name STRING NOT NULL COMMENT 'Rack label',
  rack_units INT NOT NULL COMMENT 'Available rack units',
  power_capacity_kw DOUBLE NOT NULL COMMENT 'Rated power capacity',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT rack_pk PRIMARY KEY (rack_id),
  CONSTRAINT rack_room_id_fk FOREIGN KEY (room_id) REFERENCES network.room (room_id)
)
COMMENT 'A rack providing mounting space and power in an equipment room.';

CREATE TABLE IF NOT EXISTS billing.collection_case (
  collection_case_id STRING NOT NULL COMMENT 'Case identifier',
  billing_account_id STRING NOT NULL COMMENT 'Billing account',
  overdue_amount DECIMAL(12,2) NOT NULL COMMENT 'Amount overdue when opened',
  collection_stage STRING NOT NULL COMMENT 'Current stage',
  case_outcome STRING COMMENT 'Outcome',
  opened_at TIMESTAMP NOT NULL COMMENT 'Opened',
  closed_at TIMESTAMP COMMENT 'Closed',
  closure_method STRING COMMENT 'Settlement source for a closed collection episode, empty while open',
  CONSTRAINT collection_case_pk PRIMARY KEY (collection_case_id),
  CONSTRAINT collection_case_billing_account_id_fk FOREIGN KEY (billing_account_id) REFERENCES commercial.billing_account (billing_account_id)
)
COMMENT 'Overdue billing accounts in collections, by stage.';

CREATE TABLE IF NOT EXISTS billing.customer_bill (
  customer_bill_id STRING NOT NULL COMMENT 'Bill identifier',
  billing_account_id STRING NOT NULL COMMENT 'Billing account',
  bill_cycle_id STRING NOT NULL COMMENT 'Cycle',
  bill_number STRING NOT NULL COMMENT 'Number printed on the bill',
  bill_date DATE NOT NULL COMMENT 'Issued',
  billing_period_start DATE NOT NULL COMMENT 'Period start',
  billing_period_end DATE NOT NULL COMMENT 'Period end',
  payment_due_date DATE NOT NULL COMMENT 'Due',
  amount_due DECIMAL(12,2) NOT NULL COMMENT 'Total due',
  tax_amount DECIMAL(12,2) NOT NULL COMMENT 'Taxes and surcharges',
  previous_balance DECIMAL(12,2) COMMENT 'Carried balance',
  bill_status STRING NOT NULL COMMENT 'Bill state (TMF678)',
  in_dispute BOOLEAN NOT NULL COMMENT 'Whether any charge on the bill is disputed',
  currency_code STRING NOT NULL COMMENT 'Currency',
  applied_credit_amount DECIMAL(12,2) COMMENT 'Net explicitly posted noncash credits applied to this bill',
  allocated_cash_amount DECIMAL(12,2) COMMENT 'Actual successful cash allocated to this bill by the snapshot',
  outstanding_amount DECIMAL(12,2) COMMENT 'Gross amount due less allocated cash and applied noncash credit, floored at zero',
  CONSTRAINT customer_bill_pk PRIMARY KEY (customer_bill_id),
  CONSTRAINT customer_bill_billing_account_id_fk FOREIGN KEY (billing_account_id) REFERENCES commercial.billing_account (billing_account_id),
  CONSTRAINT customer_bill_bill_cycle_id_fk FOREIGN KEY (bill_cycle_id) REFERENCES billing.bill_cycle (bill_cycle_id)
)
COMMENT 'A bill issued to a billing account (SID CustomerBill; TMF678).';

CREATE TABLE IF NOT EXISTS billing.payment (
  customer_payment_id STRING NOT NULL COMMENT 'Payment identifier',
  billing_account_id STRING NOT NULL COMMENT 'Billing account',
  payment_method STRING NOT NULL COMMENT 'Method',
  payment_channel STRING NOT NULL COMMENT 'Channel',
  amount DECIMAL(12,2) NOT NULL COMMENT 'Amount',
  payment_date TIMESTAMP NOT NULL COMMENT 'Received',
  payment_status STRING NOT NULL COMMENT 'Status',
  CONSTRAINT payment_pk PRIMARY KEY (customer_payment_id),
  CONSTRAINT payment_billing_account_id_fk FOREIGN KEY (billing_account_id) REFERENCES commercial.billing_account (billing_account_id)
)
COMMENT 'Payments received from customers (SID CustomerPayment; TMF676).';

CREATE TABLE IF NOT EXISTS commercial.product (
  product_id STRING NOT NULL COMMENT 'Product identifier',
  customer_id STRING NOT NULL COMMENT 'Owner',
  billing_account_id STRING NOT NULL COMMENT 'Billing account it is charged to',
  product_offering_id STRING NOT NULL COMMENT 'Offering bought',
  parent_product_id STRING COMMENT 'Plan or bundle this product sits under, e.g. lines on a family or shared plan',
  product_status STRING NOT NULL COMMENT 'Product status (TMF637)',
  service_address_id STRING COMMENT 'Where a fixed product is delivered',
  start_date TIMESTAMP NOT NULL COMMENT 'Activation',
  termination_date TIMESTAMP COMMENT 'Termination',
  termination_reason STRING COMMENT 'Why it ended',
  CONSTRAINT product_pk PRIMARY KEY (product_id),
  CONSTRAINT product_customer_id_fk FOREIGN KEY (customer_id) REFERENCES commercial.customer (customer_id),
  CONSTRAINT product_billing_account_id_fk FOREIGN KEY (billing_account_id) REFERENCES commercial.billing_account (billing_account_id),
  CONSTRAINT product_product_offering_id_fk FOREIGN KEY (product_offering_id) REFERENCES commercial.product_offering (product_offering_id),
  CONSTRAINT product_parent_product_id_fk FOREIGN KEY (parent_product_id) REFERENCES commercial.product (product_id),
  CONSTRAINT product_service_address_id_fk FOREIGN KEY (service_address_id) REFERENCES reference.geographic_address (geographic_address_id)
)
COMMENT 'A product a customer holds: a line, a fiber plan, a financed phone (SID Product).';

CREATE TABLE IF NOT EXISTS commercial.product_order (
  product_order_id STRING NOT NULL COMMENT 'Order identifier',
  customer_id STRING NOT NULL COMMENT 'Ordering customer',
  billing_account_id STRING COMMENT 'Billing account',
  sales_channel_id STRING NOT NULL COMMENT 'Where it was ordered',
  quote_id STRING COMMENT 'Quote it came from',
  order_status STRING NOT NULL COMMENT 'Order state (TMF622)',
  order_date TIMESTAMP NOT NULL COMMENT 'Placed',
  requested_completion_date TIMESTAMP COMMENT 'Requested completion',
  completion_date TIMESTAMP COMMENT 'Completed',
  CONSTRAINT product_order_pk PRIMARY KEY (product_order_id),
  CONSTRAINT product_order_customer_id_fk FOREIGN KEY (customer_id) REFERENCES commercial.customer (customer_id),
  CONSTRAINT product_order_billing_account_id_fk FOREIGN KEY (billing_account_id) REFERENCES commercial.billing_account (billing_account_id),
  CONSTRAINT product_order_sales_channel_id_fk FOREIGN KEY (sales_channel_id) REFERENCES commercial.sales_channel (sales_channel_id),
  CONSTRAINT product_order_quote_id_fk FOREIGN KEY (quote_id) REFERENCES commercial.quote (quote_id)
)
COMMENT 'A customer''s order to add, change or remove products (SID ProductOrder; TMF622).';

CREATE TABLE IF NOT EXISTS network.equipment (
  equipment_id STRING NOT NULL COMMENT 'Chassis identifier',
  rack_id STRING NOT NULL COMMENT 'Rack containing the chassis',
  equipment_type STRING NOT NULL COMMENT 'Physical chassis function',
  vendor STRING NOT NULL COMMENT 'Synthetic equipment vendor',
  serial_number STRING NOT NULL COMMENT 'Manufacturer serial number',
  power_draw_watts DOUBLE NOT NULL COMMENT 'Typical power draw',
  administrative_state STRING NOT NULL COMMENT 'Administrative state',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT equipment_pk PRIMARY KEY (equipment_id),
  CONSTRAINT equipment_rack_id_fk FOREIGN KEY (rack_id) REFERENCES network.rack (rack_id)
)
COMMENT 'A physical chassis mounted in a rack, shared by its logical functions.';

CREATE TABLE IF NOT EXISTS billing.payment_allocation (
  payment_allocation_id STRING NOT NULL COMMENT 'Allocation identifier',
  customer_payment_id STRING NOT NULL COMMENT 'Payment',
  customer_bill_id STRING NOT NULL COMMENT 'Bill paid',
  allocated_amount DECIMAL(12,2) NOT NULL COMMENT 'Amount applied',
  allocated_at TIMESTAMP NOT NULL COMMENT 'Applied',
  CONSTRAINT payment_allocation_pk PRIMARY KEY (payment_allocation_id),
  CONSTRAINT payment_allocation_customer_payment_id_fk FOREIGN KEY (customer_payment_id) REFERENCES billing.payment (customer_payment_id),
  CONSTRAINT payment_allocation_customer_bill_id_fk FOREIGN KEY (customer_bill_id) REFERENCES billing.customer_bill (customer_bill_id)
)
COMMENT 'How a payment is split across bills (SID PaymentAllocation).';

CREATE TABLE IF NOT EXISTS charging.balance (
  prepay_balance_id STRING NOT NULL COMMENT 'Balance identifier',
  product_id STRING NOT NULL COMMENT 'Prepaid line or plan',
  balance_type STRING NOT NULL COMMENT 'What the balance holds',
  remaining_amount DECIMAL(14,4) NOT NULL COMMENT 'Remaining',
  unit_of_measure STRING NOT NULL COMMENT 'Unit',
  balance_status STRING NOT NULL COMMENT 'Status',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT balance_pk PRIMARY KEY (prepay_balance_id),
  CONSTRAINT balance_product_id_fk FOREIGN KEY (product_id) REFERENCES commercial.product (product_id)
)
COMMENT 'Prepaid balances and allowance buckets on a prepaid line: money, data, minutes (SID Bucket; TMF654).';

CREATE TABLE IF NOT EXISTS commercial.campaign_response (
  campaign_response_id STRING NOT NULL COMMENT 'Response identifier',
  marketing_campaign_id STRING NOT NULL COMMENT 'Campaign',
  party_id STRING NOT NULL COMMENT 'Party targeted',
  response_type STRING NOT NULL COMMENT 'Response',
  product_order_id STRING COMMENT 'Order it led to',
  responded_at TIMESTAMP NOT NULL COMMENT 'When',
  customer_id STRING COMMENT 'Customer relationship used for event-time campaign eligibility. Null for prospects without an effective relationship',
  CONSTRAINT campaign_response_pk PRIMARY KEY (campaign_response_id),
  CONSTRAINT campaign_response_marketing_campaign_id_fk FOREIGN KEY (marketing_campaign_id) REFERENCES commercial.campaign (marketing_campaign_id),
  CONSTRAINT campaign_response_party_id_fk FOREIGN KEY (party_id) REFERENCES commercial.party (party_id),
  CONSTRAINT campaign_response_product_order_id_fk FOREIGN KEY (product_order_id) REFERENCES commercial.product_order (product_order_id),
  CONSTRAINT campaign_response_customer_id_fk FOREIGN KEY (customer_id) REFERENCES commercial.customer (customer_id)
)
COMMENT 'How each targeted party responded to a campaign.';

CREATE TABLE IF NOT EXISTS commercial.opportunity (
  opportunity_id STRING NOT NULL COMMENT 'Opportunity identifier',
  lead_id STRING NOT NULL COMMENT 'Originating sales lead',
  quote_id STRING NOT NULL COMMENT 'Commercial proposal',
  product_order_id STRING COMMENT 'First accepted conversion order, when present',
  opportunity_stage STRING NOT NULL COMMENT 'Sales stage derived from proposal and order state',
  expected_monthly_amount DECIMAL(12,2) NOT NULL COMMENT 'Quoted recurring value',
  expected_one_time_amount DECIMAL(12,2) NOT NULL COMMENT 'Quoted one-time value',
  win_probability DOUBLE NOT NULL COMMENT 'Reference scenario probability for the current stage',
  opened_at TIMESTAMP NOT NULL COMMENT 'Proposal creation',
  expected_close_date DATE COMMENT 'Quote expiry or requested order completion',
  closed_at TIMESTAMP COMMENT 'Observed successful order time or quote-expiry loss',
  CONSTRAINT opportunity_pk PRIMARY KEY (opportunity_id),
  CONSTRAINT opportunity_lead_id_fk FOREIGN KEY (lead_id) REFERENCES commercial.lead (lead_id),
  CONSTRAINT opportunity_quote_id_fk FOREIGN KEY (quote_id) REFERENCES commercial.quote (quote_id),
  CONSTRAINT opportunity_product_order_id_fk FOREIGN KEY (product_order_id) REFERENCES commercial.product_order (product_order_id)
)
COMMENT 'A quoted sales opportunity linked to its lead and actual order conversion.';

CREATE TABLE IF NOT EXISTS commercial.product_characteristic (
  product_characteristic_id STRING NOT NULL COMMENT 'Value identifier',
  product_id STRING NOT NULL COMMENT 'Product',
  product_spec_characteristic_id STRING NOT NULL COMMENT 'Characteristic',
  characteristic_value STRING NOT NULL COMMENT 'Value',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT product_characteristic_pk PRIMARY KEY (product_characteristic_id),
  CONSTRAINT product_characteristic_product_id_fk FOREIGN KEY (product_id) REFERENCES commercial.product (product_id),
  CONSTRAINT product_characteristic_product_spec_characteristic_id_fk FOREIGN KEY (product_spec_characteristic_id) REFERENCES commercial.product_spec_characteristic (product_spec_characteristic_id)
)
COMMENT 'The values a customer''s product has, e.g. 256 GB, 1 Gbps, unlimited (SID ProductCharacteristic).';

CREATE TABLE IF NOT EXISTS commercial.product_offering_history (
  product_offering_history_id STRING NOT NULL COMMENT 'Version identifier',
  product_id STRING NOT NULL COMMENT 'Product',
  product_offering_id STRING NOT NULL COMMENT 'Offering during this interval',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT product_offering_history_pk PRIMARY KEY (product_offering_history_id),
  CONSTRAINT product_offering_history_product_id_fk FOREIGN KEY (product_id) REFERENCES commercial.product (product_id),
  CONSTRAINT product_offering_history_product_offering_id_fk FOREIGN KEY (product_offering_id) REFERENCES commercial.product_offering (product_offering_id)
)
COMMENT 'Effective-dated offering held by a product, including plan changes.';

CREATE TABLE IF NOT EXISTS commercial.product_order_item (
  product_order_item_id STRING NOT NULL COMMENT 'Order item identifier',
  product_order_id STRING NOT NULL COMMENT 'Order',
  product_offering_id STRING NOT NULL COMMENT 'Offering ordered',
  product_id STRING COMMENT 'Product created or changed',
  action STRING NOT NULL COMMENT 'Action',
  quantity INT NOT NULL COMMENT 'Quantity',
  item_status STRING NOT NULL COMMENT 'Order item state (TMF622)',
  item_price DECIMAL(12,2) COMMENT 'Price at order',
  CONSTRAINT product_order_item_pk PRIMARY KEY (product_order_item_id),
  CONSTRAINT product_order_item_product_order_id_fk FOREIGN KEY (product_order_id) REFERENCES commercial.product_order (product_order_id),
  CONSTRAINT product_order_item_product_offering_id_fk FOREIGN KEY (product_offering_id) REFERENCES commercial.product_offering (product_offering_id),
  CONSTRAINT product_order_item_product_id_fk FOREIGN KEY (product_id) REFERENCES commercial.product (product_id)
)
COMMENT 'One line of a product order (SID ProductOrderItem).';

CREATE TABLE IF NOT EXISTS commercial.product_price (
  product_price_id STRING NOT NULL COMMENT 'Product price identifier',
  product_id STRING NOT NULL COMMENT 'Product',
  product_offering_price_id STRING NOT NULL COMMENT 'Offering price it came from',
  amount DECIMAL(12,2) NOT NULL COMMENT 'Charged amount',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT product_price_pk PRIMARY KEY (product_price_id),
  CONSTRAINT product_price_product_id_fk FOREIGN KEY (product_id) REFERENCES commercial.product (product_id),
  CONSTRAINT product_price_product_offering_price_id_fk FOREIGN KEY (product_offering_price_id) REFERENCES commercial.product_offering_price (product_offering_price_id)
)
COMMENT 'The price a product is actually charged, from its offering price (SID ProductPrice).';

CREATE TABLE IF NOT EXISTS commercial.product_price_alteration (
  product_price_alteration_id STRING NOT NULL COMMENT 'Alteration identifier',
  product_id STRING NOT NULL COMMENT 'Product',
  promotion_id STRING COMMENT 'Promotion behind it',
  alteration_type STRING NOT NULL COMMENT 'Kind of alteration',
  amount DECIMAL(12,2) COMMENT 'Fixed amount off',
  percentage DECIMAL(5,2) COMMENT 'Percentage off',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  originating_product_order_id STRING COMMENT 'Completed order that produced this benefit application; null when no causal order is proven',
  CONSTRAINT product_price_alteration_pk PRIMARY KEY (product_price_alteration_id),
  CONSTRAINT product_price_alteration_product_id_fk FOREIGN KEY (product_id) REFERENCES commercial.product (product_id),
  CONSTRAINT product_price_alteration_promotion_id_fk FOREIGN KEY (promotion_id) REFERENCES commercial.promotion (promotion_id),
  CONSTRAINT product_price_alteration_originating_product_order_id_fk FOREIGN KEY (originating_product_order_id) REFERENCES commercial.product_order (product_order_id)
)
COMMENT 'Discounts and credits applied to a product''s price (SID PriceAlteration).';

CREATE TABLE IF NOT EXISTS network.access_node (
  access_node_id STRING NOT NULL COMMENT 'Node identifier',
  resource_specification_id STRING NOT NULL COMMENT 'Make and model',
  node_type STRING NOT NULL COMMENT 'Type',
  technology STRING NOT NULL COMMENT 'Technology',
  geographic_area_id STRING NOT NULL COMMENT 'Market',
  port_count INT NOT NULL COMMENT 'Ports',
  ports_in_use INT NOT NULL COMMENT 'Ports in use',
  administrative_state STRING NOT NULL COMMENT 'Administrative state (X.731)',
  operational_state STRING NOT NULL COMMENT 'Operational state (X.731)',
  commissioned_date DATE NOT NULL COMMENT 'In service since',
  equipment_id STRING NOT NULL COMMENT 'Physical multiservice chassis in the same market',
  CONSTRAINT access_node_pk PRIMARY KEY (access_node_id),
  CONSTRAINT access_node_resource_specification_id_fk FOREIGN KEY (resource_specification_id) REFERENCES network.resource_specification (resource_specification_id),
  CONSTRAINT access_node_geographic_area_id_fk FOREIGN KEY (geographic_area_id) REFERENCES reference.geographic_area (geographic_area_id),
  CONSTRAINT access_node_equipment_id_fk FOREIGN KEY (equipment_id) REFERENCES network.equipment (equipment_id)
)
COMMENT 'Fixed-network access equipment: OLTs, DSLAMs, Ethernet aggregation (SID PhysicalResource).';

CREATE TABLE IF NOT EXISTS network.device (
  device_id STRING NOT NULL COMMENT 'Device identifier',
  resource_specification_id STRING NOT NULL COMMENT 'Make and model',
  imei STRING NOT NULL COMMENT 'Equipment identity',
  eid STRING COMMENT 'eUICC identifier, for eSIM-capable devices',
  device_category STRING NOT NULL COMMENT 'Category',
  ownership_type STRING NOT NULL COMMENT 'How the customer holds it',
  product_id STRING COMMENT 'Device product, when bought from the operator',
  device_status STRING NOT NULL COMMENT 'Status',
  acquired_at TIMESTAMP COMMENT 'Acquired',
  CONSTRAINT device_pk PRIMARY KEY (device_id),
  CONSTRAINT device_resource_specification_id_fk FOREIGN KEY (resource_specification_id) REFERENCES network.resource_specification (resource_specification_id),
  CONSTRAINT device_product_id_fk FOREIGN KEY (product_id) REFERENCES commercial.product (product_id)
)
COMMENT 'Customer devices: phones, tablets, wearables, hotspots (SID PhysicalResource).';

CREATE TABLE IF NOT EXISTS network.enodeb (
  enodeb_id STRING NOT NULL COMMENT 'eNodeB identifier',
  cell_site_id STRING NOT NULL COMMENT 'Serving site',
  equipment_id STRING NOT NULL COMMENT 'Baseband chassis at this site',
  enodeb_name STRING NOT NULL COMMENT 'Base station name',
  tracking_area_code INT NOT NULL COMMENT 'LTE tracking area code',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT enodeb_pk PRIMARY KEY (enodeb_id),
  CONSTRAINT enodeb_cell_site_id_fk FOREIGN KEY (cell_site_id) REFERENCES network.site (cell_site_id),
  CONSTRAINT enodeb_equipment_id_fk FOREIGN KEY (equipment_id) REFERENCES network.equipment (equipment_id)
)
COMMENT 'An LTE base station deployed on the site''s physical baseband chassis.';

CREATE TABLE IF NOT EXISTS network.gnb (
  gnb_id STRING NOT NULL COMMENT 'gNodeB identifier',
  cell_site_id STRING NOT NULL COMMENT 'Serving site',
  equipment_id STRING NOT NULL COMMENT 'Baseband chassis at this site',
  gnb_name STRING NOT NULL COMMENT 'Base station name',
  tracking_area_code INT NOT NULL COMMENT '5G tracking area code',
  deployment_mode STRING NOT NULL COMMENT '5G deployment mode',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT gnb_pk PRIMARY KEY (gnb_id),
  CONSTRAINT gnb_cell_site_id_fk FOREIGN KEY (cell_site_id) REFERENCES network.site (cell_site_id),
  CONSTRAINT gnb_equipment_id_fk FOREIGN KEY (equipment_id) REFERENCES network.equipment (equipment_id)
)
COMMENT 'A 5G NR base station deployed on the site''s physical baseband chassis.';

CREATE TABLE IF NOT EXISTS network.host (
  host_id STRING NOT NULL COMMENT 'Host identifier',
  cluster_id STRING NOT NULL COMMENT 'Compute cluster',
  equipment_id STRING NOT NULL COMMENT 'Server chassis at the same site',
  hostname STRING NOT NULL COMMENT 'Host name',
  cpu_cores INT NOT NULL COMMENT 'Installed physical CPU cores',
  memory_gb INT NOT NULL COMMENT 'Installed RAM',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT host_pk PRIMARY KEY (host_id),
  CONSTRAINT host_cluster_id_fk FOREIGN KEY (cluster_id) REFERENCES network.cluster (cluster_id),
  CONSTRAINT host_equipment_id_fk FOREIGN KEY (equipment_id) REFERENCES network.equipment (equipment_id)
)
COMMENT 'A physical compute host participating in a network cloud cluster.';

CREATE TABLE IF NOT EXISTS network.msisdn (
  phone_number_id STRING NOT NULL COMMENT 'Number identifier',
  phone_number STRING NOT NULL COMMENT 'Number in E.164 format',
  number_type STRING NOT NULL COMMENT 'Kind of number',
  number_status STRING NOT NULL COMMENT 'Status',
  geographic_area_id STRING COMMENT 'Rate center or market',
  assigned_at TIMESTAMP COMMENT 'Assigned to a service',
  allocation_product_id STRING COMMENT 'Product whose telephone line allocated this number. Empty for spare inventory',
  CONSTRAINT msisdn_pk PRIMARY KEY (phone_number_id),
  CONSTRAINT msisdn_geographic_area_id_fk FOREIGN KEY (geographic_area_id) REFERENCES reference.geographic_area (geographic_area_id),
  CONSTRAINT msisdn_allocation_product_id_fk FOREIGN KEY (allocation_product_id) REFERENCES commercial.product (product_id)
)
COMMENT 'Telephone numbers, mobile and fixed (SID LogicalResource: TelephoneNumber).';

CREATE TABLE IF NOT EXISTS network.router (
  equipment_id STRING NOT NULL COMMENT 'Physical router chassis identifier',
  routing_role STRING NOT NULL COMMENT 'Transport topology role',
  routing_protocol STRING NOT NULL COMMENT 'Supported control-plane protocols',
  max_throughput_gbps INT NOT NULL COMMENT 'Rated switching throughput',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT router_pk PRIMARY KEY (equipment_id),
  CONSTRAINT router_equipment_id_fk FOREIGN KEY (equipment_id) REFERENCES network.equipment (equipment_id)
)
COMMENT 'The router function of a physical transport chassis.';

CREATE TABLE IF NOT EXISTS network.shelf (
  shelf_id STRING NOT NULL COMMENT 'Shelf identifier',
  equipment_id STRING NOT NULL COMMENT 'Containing chassis',
  shelf_number INT NOT NULL COMMENT 'Shelf position in the chassis',
  supported_slot_count INT NOT NULL COMMENT 'Number of card slots',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT shelf_pk PRIMARY KEY (shelf_id),
  CONSTRAINT shelf_equipment_id_fk FOREIGN KEY (equipment_id) REFERENCES network.equipment (equipment_id)
)
COMMENT 'A physical shelf in a network chassis.';

CREATE TABLE IF NOT EXISTS network.switch (
  equipment_id STRING NOT NULL COMMENT 'Physical switch chassis identifier',
  switching_role STRING NOT NULL COMMENT 'Switching role',
  vlan_capacity INT NOT NULL COMMENT 'Supported VLAN count',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT switch_pk PRIMARY KEY (equipment_id),
  CONSTRAINT switch_equipment_id_fk FOREIGN KEY (equipment_id) REFERENCES network.equipment (equipment_id)
)
COMMENT 'The Ethernet-switch function of a physical transport chassis.';

CREATE TABLE IF NOT EXISTS service.service_order (
  service_order_id STRING NOT NULL COMMENT 'Service order identifier',
  product_order_id STRING NOT NULL COMMENT 'Product order it fulfils',
  order_status STRING NOT NULL COMMENT 'Service order state (TMF641)',
  requested_at TIMESTAMP NOT NULL COMMENT 'Requested',
  completed_at TIMESTAMP COMMENT 'Completed',
  CONSTRAINT service_order_pk PRIMARY KEY (service_order_id),
  CONSTRAINT service_order_product_order_id_fk FOREIGN KEY (product_order_id) REFERENCES commercial.product_order (product_order_id)
)
COMMENT 'Fulfilment of a product order in the network (SID ServiceOrder; TMF641).';

CREATE TABLE IF NOT EXISTS billing.payment_plan (
  payment_plan_id STRING NOT NULL COMMENT 'Plan identifier',
  billing_account_id STRING NOT NULL COMMENT 'Billing account',
  product_id STRING COMMENT 'Device product financed',
  device_id STRING COMMENT 'Device financed',
  trade_in_device_id STRING COMMENT 'Device traded in',
  trade_in_credit_amount DECIMAL(12,2) COMMENT 'Trade-in credit',
  plan_type STRING NOT NULL COMMENT 'Type',
  principal_amount DECIMAL(12,2) NOT NULL COMMENT 'Amount financed',
  installment_amount DECIMAL(12,2) NOT NULL COMMENT 'Monthly installment',
  number_of_installments INT NOT NULL COMMENT 'Installments',
  installments_remaining INT NOT NULL COMMENT 'Remaining',
  plan_status STRING NOT NULL COMMENT 'Status',
  start_date DATE NOT NULL COMMENT 'First installment',
  end_date DATE COMMENT 'Last installment',
  CONSTRAINT payment_plan_pk PRIMARY KEY (payment_plan_id),
  CONSTRAINT payment_plan_billing_account_id_fk FOREIGN KEY (billing_account_id) REFERENCES commercial.billing_account (billing_account_id),
  CONSTRAINT payment_plan_product_id_fk FOREIGN KEY (product_id) REFERENCES commercial.product (product_id),
  CONSTRAINT payment_plan_device_id_fk FOREIGN KEY (device_id) REFERENCES network.device (device_id),
  CONSTRAINT payment_plan_trade_in_device_id_fk FOREIGN KEY (trade_in_device_id) REFERENCES network.device (device_id)
)
COMMENT 'Device installment plans and payment arrangements (SID PaymentPlan).';

CREATE TABLE IF NOT EXISTS charging.balance_top_up (
  balance_top_up_id STRING NOT NULL COMMENT 'Top-up identifier',
  prepay_balance_id STRING NOT NULL COMMENT 'Balance topped up',
  top_up_channel STRING NOT NULL COMMENT 'Channel',
  amount DECIMAL(12,2) NOT NULL COMMENT 'Amount',
  voucher_serial_masked STRING COMMENT 'Voucher serial, for voucher top-ups',
  top_up_status STRING NOT NULL COMMENT 'Status',
  requested_at TIMESTAMP NOT NULL COMMENT 'When',
  CONSTRAINT balance_top_up_pk PRIMARY KEY (balance_top_up_id),
  CONSTRAINT balance_top_up_prepay_balance_id_fk FOREIGN KEY (prepay_balance_id) REFERENCES charging.balance (prepay_balance_id)
)
COMMENT 'Top-ups of a prepaid balance: card, retail voucher, automatic refill (SID BalanceTopup; TMF654).';

CREATE TABLE IF NOT EXISTS intent.intent (
  network_intent_id STRING NOT NULL COMMENT 'Intent identifier',
  access_node_id STRING COMMENT 'Managed fixed-access node, empty for mobile intents',
  objective STRING NOT NULL COMMENT 'Desired outcome',
  target_utilization_pct DOUBLE NOT NULL COMMENT 'Maximum desired utilization',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  radio_cell_id STRING COMMENT 'Managed mobile cell, empty for fixed-access intents',
  intent_name STRING NOT NULL COMMENT 'Operator objective name',
  intent_status STRING NOT NULL COMMENT 'Lifecycle state of the objective',
  CONSTRAINT intent_pk PRIMARY KEY (network_intent_id),
  CONSTRAINT intent_access_node_id_fk FOREIGN KEY (access_node_id) REFERENCES network.access_node (access_node_id),
  CONSTRAINT intent_radio_cell_id_fk FOREIGN KEY (radio_cell_id) REFERENCES network.radio_cell (radio_cell_id)
)
COMMENT 'Optional desired network outcome attached to one fixed-access node or mobile radio cell.';

CREATE TABLE IF NOT EXISTS network.access_node_performance_daily (
  access_node_id STRING NOT NULL COMMENT 'Node',
  measure_date DATE NOT NULL COMMENT 'Day',
  traffic_gb DOUBLE NOT NULL COMMENT 'Traffic carried',
  peak_uplink_utilization_pct DOUBLE COMMENT 'Busiest-hour uplink use',
  availability_pct DOUBLE COMMENT 'Availability',
  avg_latency_ms DOUBLE COMMENT 'Average latency',
  CONSTRAINT access_node_performance_daily_pk PRIMARY KEY (access_node_id, measure_date),
  CONSTRAINT access_node_performance_daily_access_node_id_fk FOREIGN KEY (access_node_id) REFERENCES network.access_node (access_node_id)
)
CLUSTER BY (measure_date, access_node_id)
COMMENT 'Daily performance of each fixed access node (SID ResourcePerformance).';

CREATE TABLE IF NOT EXISTS network.dslam (
  access_node_id STRING NOT NULL COMMENT 'Generic DSLAM access-node identifier',
  dsl_technology STRING NOT NULL COMMENT 'DSL technology copied from the access node',
  vectoring_enabled BOOLEAN NOT NULL COMMENT 'Whether vectoring is enabled',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT dslam_pk PRIMARY KEY (access_node_id),
  CONSTRAINT dslam_access_node_id_fk FOREIGN KEY (access_node_id) REFERENCES network.access_node (access_node_id)
)
COMMENT 'The DSL access multiplexer subtype of the fixed access-node inventory.';

CREATE TABLE IF NOT EXISTS network.imei (
  device_id STRING NOT NULL COMMENT 'Device owning this equipment identity',
  imei STRING NOT NULL COMMENT 'IMEI copied from the device inventory',
  registration_status STRING NOT NULL COMMENT 'Equipment identity register state',
  block_reason STRING COMMENT 'Reason a registered identity is blocked',
  CONSTRAINT imei_pk PRIMARY KEY (device_id),
  CONSTRAINT imei_device_id_fk FOREIGN KEY (device_id) REFERENCES network.device (device_id)
)
COMMENT 'The equipment-identity registry for customer devices, including blocked identities.';

CREATE TABLE IF NOT EXISTS network.lte_cell (
  radio_cell_id STRING NOT NULL COMMENT 'Generic LTE cell identifier',
  enodeb_id STRING NOT NULL COMMENT 'LTE base station at the same site',
  sector_id STRING NOT NULL COMMENT 'Same site and sector as the generic cell',
  carrier_id STRING NOT NULL COMMENT 'Matching LTE carrier and frequency band',
  duplex_mode STRING NOT NULL COMMENT 'Duplex mode',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT lte_cell_pk PRIMARY KEY (radio_cell_id),
  CONSTRAINT lte_cell_radio_cell_id_fk FOREIGN KEY (radio_cell_id) REFERENCES network.radio_cell (radio_cell_id),
  CONSTRAINT lte_cell_enodeb_id_fk FOREIGN KEY (enodeb_id) REFERENCES network.enodeb (enodeb_id),
  CONSTRAINT lte_cell_sector_id_fk FOREIGN KEY (sector_id) REFERENCES network.sector (sector_id),
  CONSTRAINT lte_cell_carrier_id_fk FOREIGN KEY (carrier_id) REFERENCES network.carrier (carrier_id)
)
COMMENT 'The LTE subtype of a generated radio cell, preserving its traffic and performance identity.';

CREATE TABLE IF NOT EXISTS network.nr_cell (
  radio_cell_id STRING NOT NULL COMMENT 'Generic NR cell identifier',
  gnb_id STRING NOT NULL COMMENT 'NR base station at the same site',
  sector_id STRING NOT NULL COMMENT 'Same site and sector as the generic cell',
  carrier_id STRING NOT NULL COMMENT 'Matching NR carrier and frequency band',
  numerology INT NOT NULL COMMENT 'NR subcarrier-spacing numerology',
  duplex_mode STRING NOT NULL COMMENT 'Duplex mode',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT nr_cell_pk PRIMARY KEY (radio_cell_id),
  CONSTRAINT nr_cell_radio_cell_id_fk FOREIGN KEY (radio_cell_id) REFERENCES network.radio_cell (radio_cell_id),
  CONSTRAINT nr_cell_gnb_id_fk FOREIGN KEY (gnb_id) REFERENCES network.gnb (gnb_id),
  CONSTRAINT nr_cell_sector_id_fk FOREIGN KEY (sector_id) REFERENCES network.sector (sector_id),
  CONSTRAINT nr_cell_carrier_id_fk FOREIGN KEY (carrier_id) REFERENCES network.carrier (carrier_id)
)
COMMENT 'The NR subtype of a generated radio cell, preserving its traffic and performance identity.';

CREATE TABLE IF NOT EXISTS network.olt (
  access_node_id STRING NOT NULL COMMENT 'Generic OLT access-node identifier',
  pon_technology STRING NOT NULL COMMENT 'Technology copied from the access node',
  max_subscribers_per_pon INT NOT NULL COMMENT 'Supported optical split ratio',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT olt_pk PRIMARY KEY (access_node_id),
  CONSTRAINT olt_access_node_id_fk FOREIGN KEY (access_node_id) REFERENCES network.access_node (access_node_id)
)
COMMENT 'The optical-line-terminal subtype of the fixed access-node inventory.';

CREATE TABLE IF NOT EXISTS network.sim (
  sim_card_id STRING NOT NULL COMMENT 'ICCID',
  resource_specification_id STRING NOT NULL COMMENT 'SIM type',
  sim_type STRING NOT NULL COMMENT 'Physical or eSIM',
  imsi STRING NOT NULL COMMENT 'Subscriber identity',
  device_id STRING COMMENT 'Device holding the eSIM profile',
  sim_status STRING NOT NULL COMMENT 'Status',
  activated_at TIMESTAMP COMMENT 'Activated',
  allocation_product_id STRING COMMENT 'Subscriber line owning this SIM profile, empty only for unallocated stock',
  CONSTRAINT sim_pk PRIMARY KEY (sim_card_id),
  CONSTRAINT sim_resource_specification_id_fk FOREIGN KEY (resource_specification_id) REFERENCES network.resource_specification (resource_specification_id),
  CONSTRAINT sim_device_id_fk FOREIGN KEY (device_id) REFERENCES network.device (device_id),
  CONSTRAINT sim_allocation_product_id_fk FOREIGN KEY (allocation_product_id) REFERENCES commercial.product (product_id)
)
COMMENT 'Physical SIMs and eSIM profiles (SID LogicalResource / PhysicalResource).';

CREATE TABLE IF NOT EXISTS network.slot (
  slot_id STRING NOT NULL COMMENT 'Slot identifier',
  shelf_id STRING NOT NULL COMMENT 'Containing shelf',
  slot_number INT NOT NULL COMMENT 'Position within the shelf',
  slot_type STRING NOT NULL COMMENT 'Supported card function',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT slot_pk PRIMARY KEY (slot_id),
  CONSTRAINT slot_shelf_id_fk FOREIGN KEY (shelf_id) REFERENCES network.shelf (shelf_id)
)
COMMENT 'An addressable card slot in a physical shelf.';

CREATE TABLE IF NOT EXISTS network.virtual_machine (
  virtual_machine_id STRING NOT NULL COMMENT 'Virtual machine identifier',
  host_id STRING NOT NULL COMMENT 'Hosting compute node',
  vm_name STRING NOT NULL COMMENT 'Virtual machine name',
  workload_role STRING NOT NULL COMMENT 'Network workload function',
  vcpu_count INT NOT NULL COMMENT 'Allocated virtual CPUs',
  memory_gb INT NOT NULL COMMENT 'Allocated RAM',
  operating_system STRING NOT NULL COMMENT 'Guest operating system',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT virtual_machine_pk PRIMARY KEY (virtual_machine_id),
  CONSTRAINT virtual_machine_host_id_fk FOREIGN KEY (host_id) REFERENCES network.host (host_id)
)
COMMENT 'A virtualized packet-core or network application running on a physical host.';

CREATE TABLE IF NOT EXISTS operations.alarm (
  resource_alarm_id STRING NOT NULL COMMENT 'Alarm identifier',
  radio_cell_id STRING COMMENT 'Cell, for mobile alarms',
  access_node_id STRING COMMENT 'Node, for fixed alarms',
  alarm_type STRING NOT NULL COMMENT 'Alarm type (X.733, TMF642)',
  probable_cause STRING NOT NULL COMMENT 'Probable cause (X.733)',
  perceived_severity STRING NOT NULL COMMENT 'Severity (TMF642)',
  network_incident_id STRING COMMENT 'Incident it belongs to',
  raised_at TIMESTAMP NOT NULL COMMENT 'Raised',
  cleared_at TIMESTAMP COMMENT 'Cleared',
  CONSTRAINT alarm_pk PRIMARY KEY (resource_alarm_id),
  CONSTRAINT alarm_radio_cell_id_fk FOREIGN KEY (radio_cell_id) REFERENCES network.radio_cell (radio_cell_id),
  CONSTRAINT alarm_access_node_id_fk FOREIGN KEY (access_node_id) REFERENCES network.access_node (access_node_id),
  CONSTRAINT alarm_network_incident_id_fk FOREIGN KEY (network_incident_id) REFERENCES operations.incident (network_incident_id)
)
COMMENT 'Alarms raised by network equipment (SID Alarm; TMF642).';

CREATE TABLE IF NOT EXISTS service.customer_facing_service (
  customer_facing_service_id STRING NOT NULL COMMENT 'Service identifier',
  product_id STRING NOT NULL COMMENT 'Product it delivers',
  service_specification_id STRING NOT NULL COMMENT 'Specification',
  phone_number_id STRING COMMENT 'Number, for mobile and voice services',
  service_address_id STRING COMMENT 'Address, for fixed services',
  service_status STRING NOT NULL COMMENT 'Service state (TMF638)',
  start_date TIMESTAMP NOT NULL COMMENT 'Activated',
  end_date TIMESTAMP COMMENT 'Ended',
  CONSTRAINT customer_facing_service_pk PRIMARY KEY (customer_facing_service_id),
  CONSTRAINT customer_facing_service_product_id_fk FOREIGN KEY (product_id) REFERENCES commercial.product (product_id),
  CONSTRAINT customer_facing_service_service_specification_id_fk FOREIGN KEY (service_specification_id) REFERENCES service.service_specification (service_specification_id),
  CONSTRAINT customer_facing_service_phone_number_id_fk FOREIGN KEY (phone_number_id) REFERENCES network.msisdn (phone_number_id),
  CONSTRAINT customer_facing_service_service_address_id_fk FOREIGN KEY (service_address_id) REFERENCES reference.geographic_address (geographic_address_id)
)
COMMENT 'A service as the customer sees it: a mobile line, an internet connection (SID CustomerFacingService).';

CREATE TABLE IF NOT EXISTS analytics.churn_event (
  churn_event_id STRING NOT NULL COMMENT 'Event identifier derived from the terminated product',
  customer_id STRING NOT NULL COMMENT 'Owner of the terminated product. This does not imply whole-customer closure',
  customer_facing_service_id STRING COMMENT 'Earliest associated representative service. The event grain remains the terminated product',
  churn_type STRING NOT NULL COMMENT 'Type',
  product_line STRING NOT NULL COMMENT 'Line of business',
  reason_code STRING COMMENT 'Reason',
  churn_date DATE NOT NULL COMMENT 'Product termination date',
  CONSTRAINT churn_event_pk PRIMARY KEY (churn_event_id),
  CONSTRAINT churn_event_customer_id_fk FOREIGN KEY (customer_id) REFERENCES commercial.customer (customer_id),
  CONSTRAINT churn_event_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id)
)
COMMENT 'One cancellation event per terminated core commercial product in the reporting period. Upgrade replacements are excluded. The customer may retain other services and remain active.';

CREATE TABLE IF NOT EXISTS analytics.service_daily_snapshot (
  customer_facing_service_id STRING NOT NULL COMMENT 'Service',
  snapshot_date DATE NOT NULL COMMENT 'Day',
  service_status STRING NOT NULL COMMENT 'Status that day',
  product_offering_id STRING NOT NULL COMMENT 'Offering that day',
  geographic_area_id STRING COMMENT 'Market',
  CONSTRAINT service_daily_snapshot_pk PRIMARY KEY (customer_facing_service_id, snapshot_date),
  CONSTRAINT service_daily_snapshot_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT service_daily_snapshot_product_offering_id_fk FOREIGN KEY (product_offering_id) REFERENCES commercial.product_offering (product_offering_id),
  CONSTRAINT service_daily_snapshot_geographic_area_id_fk FOREIGN KEY (geographic_area_id) REFERENCES reference.geographic_area (geographic_area_id)
)
CLUSTER BY (snapshot_date, customer_facing_service_id)
COMMENT 'State of every customer-facing service each day.';

CREATE TABLE IF NOT EXISTS billing.bill_item (
  applied_customer_billing_rate_id STRING NOT NULL COMMENT 'Charge identifier',
  billing_account_id STRING NOT NULL COMMENT 'Billing account',
  customer_bill_id STRING COMMENT 'Bill it appears on; empty while unbilled',
  product_id STRING COMMENT 'Product charged',
  rate_type STRING NOT NULL COMMENT 'Kind of charge',
  payment_plan_id STRING COMMENT 'Financing plan charged by this item, when applicable',
  charge_subtype STRING COMMENT 'Detail, e.g. which tax or surcharge',
  description STRING NOT NULL COMMENT 'Text on the bill',
  charge_date DATE NOT NULL COMMENT 'Charge date',
  period_start DATE COMMENT 'Period covered',
  period_end DATE COMMENT 'Period covered',
  amount DECIMAL(12,2) NOT NULL COMMENT 'Amount (negative for discounts)',
  tax_jurisdiction_id STRING COMMENT 'Taxing authority, for tax lines',
  CONSTRAINT bill_item_pk PRIMARY KEY (applied_customer_billing_rate_id),
  CONSTRAINT bill_item_billing_account_id_fk FOREIGN KEY (billing_account_id) REFERENCES commercial.billing_account (billing_account_id),
  CONSTRAINT bill_item_customer_bill_id_fk FOREIGN KEY (customer_bill_id) REFERENCES billing.customer_bill (customer_bill_id),
  CONSTRAINT bill_item_product_id_fk FOREIGN KEY (product_id) REFERENCES commercial.product (product_id),
  CONSTRAINT bill_item_payment_plan_id_fk FOREIGN KEY (payment_plan_id) REFERENCES billing.payment_plan (payment_plan_id),
  CONSTRAINT bill_item_tax_jurisdiction_id_fk FOREIGN KEY (tax_jurisdiction_id) REFERENCES reference.tax_jurisdiction (tax_jurisdiction_id)
)
CLUSTER BY (billing_account_id, charge_date)
COMMENT 'Each charge on a billing account: plan fees, usage, installments, discounts, taxes (SID AppliedCustomerBillingRate).';

CREATE TABLE IF NOT EXISTS commercial.service_level_agreement (
  service_level_agreement_id STRING NOT NULL COMMENT 'SLA identifier',
  agreement_id STRING NOT NULL COMMENT 'Agreement',
  service_specification_id STRING NOT NULL COMMENT 'Service covered',
  metric STRING NOT NULL COMMENT 'Metric',
  target_value DOUBLE NOT NULL COMMENT 'Target',
  credit_pct_per_breach DECIMAL(5,2) COMMENT 'Credit per breach',
  max_credit_pct_per_month DECIMAL(5,2) COMMENT 'Cap on credits in one month',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  customer_facing_service_id STRING COMMENT 'Explicit covered service, empty for a specification-scoped promise',
  CONSTRAINT service_level_agreement_pk PRIMARY KEY (service_level_agreement_id),
  CONSTRAINT service_level_agreement_agreement_id_fk FOREIGN KEY (agreement_id) REFERENCES commercial.agreement (agreement_id),
  CONSTRAINT service_level_agreement_service_specification_id_fk FOREIGN KEY (service_specification_id) REFERENCES service.service_specification (service_specification_id),
  CONSTRAINT service_level_agreement_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id)
)
COMMENT 'Service levels promised to business customers (SID ServiceLevelAgreement).';

CREATE TABLE IF NOT EXISTS intent.intent_target (
  intent_target_id STRING NOT NULL COMMENT 'Intent target identifier',
  network_intent_id STRING NOT NULL COMMENT 'Parent operator intent',
  access_node_id STRING COMMENT 'Managed fixed-access node, empty for mobile targets',
  radio_cell_id STRING COMMENT 'Managed mobile cell, empty for fixed-access targets',
  target_type STRING NOT NULL COMMENT 'Type of managed target',
  valid_from TIMESTAMP NOT NULL COMMENT 'Beginning of the effective interval',
  valid_to TIMESTAMP COMMENT 'End of the effective interval, empty while current',
  CONSTRAINT intent_target_pk PRIMARY KEY (intent_target_id),
  CONSTRAINT intent_target_network_intent_id_fk FOREIGN KEY (network_intent_id) REFERENCES intent.intent (network_intent_id),
  CONSTRAINT intent_target_access_node_id_fk FOREIGN KEY (access_node_id) REFERENCES network.access_node (access_node_id),
  CONSTRAINT intent_target_radio_cell_id_fk FOREIGN KEY (radio_cell_id) REFERENCES network.radio_cell (radio_cell_id)
)
COMMENT 'Network element to which an operator intent applies.';

CREATE TABLE IF NOT EXISTS network.card (
  card_id STRING NOT NULL COMMENT 'Card identifier',
  slot_id STRING NOT NULL COMMENT 'Occupied slot',
  card_type STRING NOT NULL COMMENT 'Installed card function',
  serial_number STRING NOT NULL COMMENT 'Card serial number',
  port_capacity INT NOT NULL COMMENT 'Number of supported physical ports',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT card_pk PRIMARY KEY (card_id),
  CONSTRAINT card_slot_id_fk FOREIGN KEY (slot_id) REFERENCES network.slot (slot_id)
)
COMMENT 'A field replaceable line or control card installed in a slot.';

CREATE TABLE IF NOT EXISTS network.kubernetes_node (
  kubernetes_node_id STRING NOT NULL COMMENT 'Kubernetes node identifier',
  virtual_machine_id STRING NOT NULL COMMENT 'Worker VM; the cluster is reached through its host',
  node_name STRING NOT NULL COMMENT 'Kubernetes node name',
  kubernetes_version STRING NOT NULL COMMENT 'Kubernetes minor version',
  schedulable BOOLEAN NOT NULL COMMENT 'Whether application workloads can be scheduled',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT kubernetes_node_pk PRIMARY KEY (kubernetes_node_id),
  CONSTRAINT kubernetes_node_virtual_machine_id_fk FOREIGN KEY (virtual_machine_id) REFERENCES network.virtual_machine (virtual_machine_id)
)
COMMENT 'A Kubernetes worker backed by a worker-role virtual machine.';

CREATE TABLE IF NOT EXISTS network.mobile_core_node (
  mobile_core_node_id STRING NOT NULL COMMENT 'Core network function identifier',
  virtual_machine_id STRING NOT NULL COMMENT 'Hosting packet-core VM',
  node_name STRING NOT NULL COMMENT 'Core function name',
  core_function STRING NOT NULL COMMENT '5G core or EPC network function',
  supported_generation STRING NOT NULL COMMENT 'Mobile generation served',
  administrative_state STRING NOT NULL COMMENT 'Administrative state',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT mobile_core_node_pk PRIMARY KEY (mobile_core_node_id),
  CONSTRAINT mobile_core_node_virtual_machine_id_fk FOREIGN KEY (virtual_machine_id) REFERENCES network.virtual_machine (virtual_machine_id)
)
COMMENT 'A virtualized EPC or 5G-core network function attached to its actual compute host.';

CREATE TABLE IF NOT EXISTS network.splitter (
  splitter_id STRING NOT NULL COMMENT 'Passive splitter identifier',
  access_node_id STRING NOT NULL COMMENT 'Parent OLT, using its inherited access-node key',
  splitter_number INT NOT NULL COMMENT 'Splitter position under the OLT',
  split_ratio INT NOT NULL COMMENT 'Number of customer-facing optical branches',
  insertion_loss_db DOUBLE NOT NULL COMMENT 'Optical insertion loss',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT splitter_pk PRIMARY KEY (splitter_id),
  CONSTRAINT splitter_access_node_id_fk FOREIGN KEY (access_node_id) REFERENCES network.olt (access_node_id)
)
COMMENT 'A passive optical splitter under one optical line terminal.';

CREATE TABLE IF NOT EXISTS operations.alarm_correlation (
  alarm_correlation_id STRING NOT NULL COMMENT 'Correlation record identifier',
  resource_alarm_id STRING NOT NULL COMMENT 'Alarm being classified',
  parent_resource_alarm_id STRING COMMENT 'Earliest alarm for this incident',
  network_incident_id STRING NOT NULL COMMENT 'Recorded incident correlation group',
  correlation_status STRING NOT NULL COMMENT 'Evidence-based classification',
  correlation_reason STRING NOT NULL COMMENT 'Why the relationship was recorded',
  correlated_at TIMESTAMP NOT NULL COMMENT 'Correlation event time',
  is_suppressed BOOLEAN NOT NULL COMMENT 'Repeated same-resource/cause notification is suppressed from downstream counting',
  CONSTRAINT alarm_correlation_pk PRIMARY KEY (alarm_correlation_id),
  CONSTRAINT alarm_correlation_resource_alarm_id_fk FOREIGN KEY (resource_alarm_id) REFERENCES operations.alarm (resource_alarm_id),
  CONSTRAINT alarm_correlation_parent_resource_alarm_id_fk FOREIGN KEY (parent_resource_alarm_id) REFERENCES operations.alarm (resource_alarm_id),
  CONSTRAINT alarm_correlation_network_incident_id_fk FOREIGN KEY (network_incident_id) REFERENCES operations.incident (network_incident_id)
)
COMMENT 'Primary and related alarms with explicit duplicate-suppression evidence within a ten-minute source window.';

CREATE TABLE IF NOT EXISTS operations.alarm_observation (
  alarm_observation_id STRING NOT NULL COMMENT 'Delivery identifier',
  resource_alarm_id STRING NOT NULL COMMENT 'Canonical source record',
  event_time TIMESTAMP NOT NULL COMMENT 'Original business event time',
  arrival_time TIMESTAMP NOT NULL COMMENT 'Time this delivery arrived',
  processed_time TIMESTAMP NOT NULL COMMENT 'Time this delivery was processed',
  delivery_sequence INT NOT NULL COMMENT 'Source delivery attempt',
  is_duplicate BOOLEAN NOT NULL COMMENT 'Repeated delivery of the same canonical source',
  source_record_key STRING NOT NULL COMMENT 'Stable source-system identity',
  CONSTRAINT alarm_observation_pk PRIMARY KEY (alarm_observation_id),
  CONSTRAINT alarm_observation_resource_alarm_id_fk FOREIGN KEY (resource_alarm_id) REFERENCES operations.alarm (resource_alarm_id)
)
COMMENT 'Source deliveries retain canonical identity and independent arrival order.';

CREATE TABLE IF NOT EXISTS operations.fraud_case (
  fraud_case_id STRING NOT NULL COMMENT 'Case identifier',
  customer_id STRING COMMENT 'Customer involved',
  customer_facing_service_id STRING COMMENT 'Service involved',
  fraud_type STRING NOT NULL COMMENT 'Type',
  detection_source STRING NOT NULL COMMENT 'How it was found',
  case_status STRING NOT NULL COMMENT 'Status',
  loss_amount DECIMAL(12,2) COMMENT 'Loss',
  detected_at TIMESTAMP NOT NULL COMMENT 'Detected',
  closed_at TIMESTAMP COMMENT 'Closed',
  CONSTRAINT fraud_case_pk PRIMARY KEY (fraud_case_id),
  CONSTRAINT fraud_case_customer_id_fk FOREIGN KEY (customer_id) REFERENCES commercial.customer (customer_id),
  CONSTRAINT fraud_case_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id)
)
COMMENT 'Suspected and confirmed fraud: subscription, SIM swap, account takeover, device, revenue share.';

CREATE TABLE IF NOT EXISTS operations.incident_impact (
  network_incident_impact_id STRING NOT NULL COMMENT 'Impact identifier',
  network_incident_id STRING NOT NULL COMMENT 'Incident',
  customer_facing_service_id STRING NOT NULL COMMENT 'Service hit',
  impact_type STRING NOT NULL COMMENT 'Impact',
  impact_start TIMESTAMP NOT NULL COMMENT 'Start',
  impact_end TIMESTAMP COMMENT 'End',
  CONSTRAINT incident_impact_pk PRIMARY KEY (network_incident_impact_id),
  CONSTRAINT incident_impact_network_incident_id_fk FOREIGN KEY (network_incident_id) REFERENCES operations.incident (network_incident_id),
  CONSTRAINT incident_impact_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id)
)
COMMENT 'Which services a network incident hit, and for how long.';

CREATE TABLE IF NOT EXISTS operations.sim_swap_event (
  sim_swap_event_id STRING NOT NULL COMMENT 'Event identifier',
  customer_facing_service_id STRING NOT NULL COMMENT 'Mobile line',
  old_sim_card_id STRING NOT NULL COMMENT 'SIM replaced',
  new_sim_card_id STRING NOT NULL COMMENT 'New SIM',
  request_channel STRING NOT NULL COMMENT 'Where it was requested',
  verification_method STRING NOT NULL COMMENT 'How the request was verified',
  occurred_at TIMESTAMP NOT NULL COMMENT 'When',
  CONSTRAINT sim_swap_event_pk PRIMARY KEY (sim_swap_event_id),
  CONSTRAINT sim_swap_event_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT sim_swap_event_old_sim_card_id_fk FOREIGN KEY (old_sim_card_id) REFERENCES network.sim (sim_card_id),
  CONSTRAINT sim_swap_event_new_sim_card_id_fk FOREIGN KEY (new_sim_card_id) REFERENCES network.sim (sim_card_id)
)
COMMENT 'SIM changes on a line and how the request was verified.';

CREATE TABLE IF NOT EXISTS policy.policy (
  automation_policy_id STRING NOT NULL COMMENT 'Policy identifier',
  network_intent_id STRING NOT NULL COMMENT 'Intent served',
  policy_mode STRING NOT NULL COMMENT 'Permitted level of automation',
  allowed_action STRING NOT NULL COMMENT 'Action allowed by the policy',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  policy_name STRING NOT NULL COMMENT 'Name of the operator authorization policy',
  CONSTRAINT policy_pk PRIMARY KEY (automation_policy_id),
  CONSTRAINT policy_network_intent_id_fk FOREIGN KEY (network_intent_id) REFERENCES intent.intent (network_intent_id)
)
COMMENT 'Policy authorizing a class of simulated remediation for an intent.';

CREATE TABLE IF NOT EXISTS service.mobile_service_performance_daily (
  mobile_service_performance_daily_id STRING NOT NULL COMMENT 'Mobile service/day proxy identity',
  customer_facing_service_id STRING NOT NULL COMMENT 'Observed mobile service',
  measure_date DATE NOT NULL COMMENT 'Radio observation day',
  window_start TIMESTAMP NOT NULL COMMENT 'First included exposure start',
  window_end TIMESTAMP NOT NULL COMMENT 'Last included exposure end, gaps remain unobserved',
  observed_seconds DOUBLE NOT NULL COMMENT 'Sum of nonoverlapping observed exposure, without extrapolation',
  sample_count INT NOT NULL COMMENT 'Number of exact association/day samples',
  availability_pct DOUBLE COMMENT 'Exposure-weighted serving-cell availability proxy',
  availability_observed_seconds DOUBLE NOT NULL COMMENT 'Exposure with known cell availability',
  avg_user_throughput_mbps DOUBLE COMMENT 'Known serving-cell throughput proxy for mobile data only',
  throughput_observed_seconds DOUBLE NOT NULL COMMENT 'Mobile-data exposure with known cell throughput',
  dropped_call_rate DOUBLE COMMENT 'Known serving-cell drop ratio for mobile voice only',
  drop_observed_seconds DOUBLE NOT NULL COMMENT 'Mobile-voice exposure with known cell drop ratio',
  CONSTRAINT mobile_service_performance_daily_pk PRIMARY KEY (mobile_service_performance_daily_id),
  CONSTRAINT mobile_service_performance_daily_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id)
)
COMMENT 'Time-weighted serving-cell daily proxies. Values describe resource context, not individually measured service experience.';

CREATE TABLE IF NOT EXISTS service.mobile_serving_association (
  mobile_serving_association_id STRING NOT NULL COMMENT 'Association identifier',
  customer_facing_service_id STRING NOT NULL COMMENT 'Mobile line',
  radio_cell_id STRING NOT NULL COMMENT 'Serving cell during the interval',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT mobile_serving_association_pk PRIMARY KEY (mobile_serving_association_id),
  CONSTRAINT mobile_serving_association_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT mobile_serving_association_radio_cell_id_fk FOREIGN KEY (radio_cell_id) REFERENCES network.radio_cell (radio_cell_id)
)
COMMENT 'Time-bounded observed serving-cell associations. A mobile line may move several times per day.';

CREATE TABLE IF NOT EXISTS service.resource_facing_service (
  resource_facing_service_id STRING NOT NULL COMMENT 'Service identifier',
  service_specification_id STRING NOT NULL COMMENT 'Specification',
  service_status STRING NOT NULL COMMENT 'Service state (TMF638)',
  start_date TIMESTAMP NOT NULL COMMENT 'Activated',
  end_date TIMESTAMP COMMENT 'Ended',
  access_node_id STRING COMMENT 'Fixed-access coverage anchor, empty for non-access resource services',
  realization_customer_facing_service_id STRING COMMENT 'Subscriber component realized here, empty for shared network services',
  CONSTRAINT resource_facing_service_pk PRIMARY KEY (resource_facing_service_id),
  CONSTRAINT resource_facing_service_service_specification_id_fk FOREIGN KEY (service_specification_id) REFERENCES service.service_specification (service_specification_id),
  CONSTRAINT resource_facing_service_access_node_id_fk FOREIGN KEY (access_node_id) REFERENCES network.access_node (access_node_id),
  CONSTRAINT resource_facing_service_realization_customer_facing_service_id_fk FOREIGN KEY (realization_customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id)
)
COMMENT 'Network services that customer-facing services run on; one can support several (SID ResourceFacingService).';

CREATE TABLE IF NOT EXISTS service.service_characteristic (
  service_characteristic_id STRING NOT NULL COMMENT 'Value identifier',
  customer_facing_service_id STRING NOT NULL COMMENT 'Service',
  service_spec_characteristic_id STRING NOT NULL COMMENT 'Characteristic',
  characteristic_value STRING NOT NULL COMMENT 'Value',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT service_characteristic_pk PRIMARY KEY (service_characteristic_id),
  CONSTRAINT service_characteristic_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT service_characteristic_service_spec_characteristic_id_fk FOREIGN KEY (service_spec_characteristic_id) REFERENCES service.service_spec_characteristic (service_spec_characteristic_id)
)
COMMENT 'The values a service has, e.g. provisioned speed, static IP, APN (SID ServiceCharacteristic).';

CREATE TABLE IF NOT EXISTS service.service_equipment_history (
  service_equipment_history_id STRING NOT NULL COMMENT 'Version identifier',
  customer_facing_service_id STRING NOT NULL COMMENT 'Fixed service',
  customer_premises_equipment_id STRING NOT NULL COMMENT 'Equipment installed',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT service_equipment_history_pk PRIMARY KEY (service_equipment_history_id),
  CONSTRAINT service_equipment_history_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT service_equipment_history_customer_premises_equipment_id_fk FOREIGN KEY (customer_premises_equipment_id) REFERENCES network.customer_premises_equipment (customer_premises_equipment_id)
)
COMMENT 'Customer equipment installed on a service during each effective interval.';

CREATE TABLE IF NOT EXISTS service.service_location_history (
  service_location_history_id STRING NOT NULL COMMENT 'Version identifier',
  customer_facing_service_id STRING NOT NULL COMMENT 'Service',
  geographic_address_id STRING NOT NULL COMMENT 'Premises during the interval',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT service_location_history_pk PRIMARY KEY (service_location_history_id),
  CONSTRAINT service_location_history_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT service_location_history_geographic_address_id_fk FOREIGN KEY (geographic_address_id) REFERENCES reference.geographic_address (geographic_address_id)
)
COMMENT 'Where a service was delivered during each effective interval.';

CREATE TABLE IF NOT EXISTS service.service_order_item (
  service_order_item_id STRING NOT NULL COMMENT 'Service order item identifier',
  service_order_id STRING NOT NULL COMMENT 'Service order',
  product_order_item_id STRING NOT NULL COMMENT 'Product order item it fulfils',
  customer_facing_service_id STRING COMMENT 'Service created or changed',
  action STRING NOT NULL COMMENT 'Action',
  item_status STRING NOT NULL COMMENT 'Item state (TMF641)',
  completed_at TIMESTAMP COMMENT 'Completed',
  CONSTRAINT service_order_item_pk PRIMARY KEY (service_order_item_id),
  CONSTRAINT service_order_item_service_order_id_fk FOREIGN KEY (service_order_id) REFERENCES service.service_order (service_order_id),
  CONSTRAINT service_order_item_product_order_item_id_fk FOREIGN KEY (product_order_item_id) REFERENCES commercial.product_order_item (product_order_item_id),
  CONSTRAINT service_order_item_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id)
)
COMMENT 'One service action in a service order; several can fulfil one product order item (SID ServiceOrderItem).';

CREATE TABLE IF NOT EXISTS service.service_performance_daily (
  customer_facing_service_id STRING NOT NULL COMMENT 'Service',
  measure_date DATE NOT NULL COMMENT 'Day',
  customer_premises_equipment_id STRING COMMENT 'Installed equipment on the measured day',
  geographic_address_id STRING COMMENT 'Service premises on the measured day',
  avg_download_mbps DOUBLE COMMENT 'Average download speed',
  sold_download_mbps DOUBLE COMMENT 'Sold speed for this service and day',
  avg_latency_ms DOUBLE COMMENT 'Average latency',
  availability_pct DOUBLE COMMENT 'Share of the day in service',
  dropped_call_rate DOUBLE COMMENT 'Dropped calls per call, for voice',
  CONSTRAINT service_performance_daily_pk PRIMARY KEY (customer_facing_service_id, measure_date),
  CONSTRAINT service_performance_daily_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT service_performance_daily_customer_premises_equipment_id_fk FOREIGN KEY (customer_premises_equipment_id) REFERENCES network.customer_premises_equipment (customer_premises_equipment_id),
  CONSTRAINT service_performance_daily_geographic_address_id_fk FOREIGN KEY (geographic_address_id) REFERENCES reference.geographic_address (geographic_address_id)
)
CLUSTER BY (measure_date, customer_facing_service_id)
COMMENT 'Daily quality of each service: speed, latency, availability.';

CREATE TABLE IF NOT EXISTS service.service_problem (
  service_problem_id STRING NOT NULL COMMENT 'Problem identifier',
  customer_facing_service_id STRING COMMENT 'Service affected, when one',
  network_incident_id STRING COMMENT 'Network incident behind it',
  problem_category STRING NOT NULL COMMENT 'Category',
  impact_level STRING NOT NULL COMMENT 'Impact',
  problem_status STRING NOT NULL COMMENT 'Service problem status (TMF656)',
  detected_at TIMESTAMP NOT NULL COMMENT 'Detected',
  resolved_at TIMESTAMP COMMENT 'Resolved',
  CONSTRAINT service_problem_pk PRIMARY KEY (service_problem_id),
  CONSTRAINT service_problem_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT service_problem_network_incident_id_fk FOREIGN KEY (network_incident_id) REFERENCES operations.incident (network_incident_id)
)
COMMENT 'A problem affecting services, from customer reports or the network (SID ServiceProblem; TMF656).';

CREATE TABLE IF NOT EXISTS usage.broadband_usage_daily (
  customer_facing_service_id STRING NOT NULL COMMENT 'Internet connection',
  usage_date DATE NOT NULL COMMENT 'Day',
  download_gb DOUBLE NOT NULL COMMENT 'Downloaded',
  upload_gb DOUBLE NOT NULL COMMENT 'Uploaded',
  peak_download_mbps DOUBLE COMMENT 'Busiest-hour speed',
  CONSTRAINT broadband_usage_daily_pk PRIMARY KEY (customer_facing_service_id, usage_date),
  CONSTRAINT broadband_usage_daily_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id)
)
CLUSTER BY (usage_date, customer_facing_service_id)
COMMENT 'Daily traffic on each home or business internet connection (SID Usage).';

CREATE TABLE IF NOT EXISTS usage.fixed_voice_usage_record (
  usage_id STRING NOT NULL COMMENT 'Usage record identifier',
  customer_facing_service_id STRING NOT NULL COMMENT 'Voice line',
  call_type STRING NOT NULL COMMENT 'Call type',
  usage_start TIMESTAMP NOT NULL COMMENT 'Start',
  duration_seconds INT NOT NULL COMMENT 'Length',
  called_country_code STRING COMMENT 'Country called, for international',
  CONSTRAINT fixed_voice_usage_record_pk PRIMARY KEY (usage_id),
  CONSTRAINT fixed_voice_usage_record_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id)
)
CLUSTER BY (customer_facing_service_id, usage_start)
COMMENT 'Home and business phone calls (SID Usage).';

CREATE TABLE IF NOT EXISTS usage.mobile_usage_record (
  usage_id STRING NOT NULL COMMENT 'Usage record identifier',
  customer_facing_service_id STRING NOT NULL COMMENT 'Mobile line',
  sim_card_id STRING COMMENT 'SIM used',
  radio_cell_id STRING COMMENT 'Serving cell',
  usage_type STRING NOT NULL COMMENT 'Usage type',
  usage_start TIMESTAMP NOT NULL COMMENT 'Start',
  duration_seconds INT COMMENT 'Call or session length',
  data_volume_mb DOUBLE COMMENT 'Data used',
  destination_type STRING COMMENT 'Destination, for calls and messages',
  usage_status STRING NOT NULL COMMENT 'Usage status (TMF635)',
  CONSTRAINT mobile_usage_record_pk PRIMARY KEY (usage_id),
  CONSTRAINT mobile_usage_record_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT mobile_usage_record_sim_card_id_fk FOREIGN KEY (sim_card_id) REFERENCES network.sim (sim_card_id),
  CONSTRAINT mobile_usage_record_radio_cell_id_fk FOREIGN KEY (radio_cell_id) REFERENCES network.radio_cell (radio_cell_id)
)
CLUSTER BY (customer_facing_service_id, usage_start)
COMMENT 'Rated mobile calls, texts and data sessions in the home network, after mediation (SID Usage; TMF635).';

CREATE TABLE IF NOT EXISTS usage.roaming_usage_record (
  usage_id STRING NOT NULL COMMENT 'Usage record identifier',
  customer_facing_service_id STRING NOT NULL COMMENT 'Mobile line',
  visited_partner_id STRING NOT NULL COMMENT 'Visited network operator',
  visited_country_code STRING NOT NULL COMMENT 'Country visited (ISO 3166)',
  usage_type STRING NOT NULL COMMENT 'Usage type',
  usage_start TIMESTAMP NOT NULL COMMENT 'Start',
  duration_seconds INT COMMENT 'Call length',
  data_volume_mb DOUBLE COMMENT 'Data used',
  wholesale_charge DECIMAL(12,2) COMMENT 'Charge from the visited operator',
  CONSTRAINT roaming_usage_record_pk PRIMARY KEY (usage_id),
  CONSTRAINT roaming_usage_record_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT roaming_usage_record_visited_partner_id_fk FOREIGN KEY (visited_partner_id) REFERENCES commercial.partner (partner_id)
)
CLUSTER BY (customer_facing_service_id, usage_start)
COMMENT 'Usage on partner networks while roaming (SID Usage).';

CREATE TABLE IF NOT EXISTS ai.model (
  model_id STRING NOT NULL COMMENT 'Registered model identifier',
  automation_policy_id STRING NOT NULL COMMENT 'Policy context in which the model is used',
  model_name STRING NOT NULL COMMENT 'Model name',
  model_type STRING NOT NULL COMMENT 'Model family',
  prediction_target STRING NOT NULL COMMENT 'Metric estimated by the model',
  valid_from TIMESTAMP NOT NULL COMMENT 'Beginning of the effective interval',
  valid_to TIMESTAMP COMMENT 'End of the effective interval, empty while current',
  CONSTRAINT model_pk PRIMARY KEY (model_id),
  CONSTRAINT model_automation_policy_id_fk FOREIGN KEY (automation_policy_id) REFERENCES policy.policy (automation_policy_id)
)
COMMENT 'Registered synthetic model used to assess network remediation recommendations.';

CREATE TABLE IF NOT EXISTS ai.recommendation (
  remediation_recommendation_id STRING NOT NULL COMMENT 'Recommendation identifier',
  network_incident_id STRING NOT NULL COMMENT 'Incident being addressed',
  automation_policy_id STRING NOT NULL COMMENT 'Applicable policy',
  confidence DOUBLE NOT NULL COMMENT 'Model confidence',
  recommended_at TIMESTAMP NOT NULL COMMENT 'Recommendation time',
  recommendation_summary STRING NOT NULL COMMENT 'Explanation of the proposed network action',
  CONSTRAINT recommendation_pk PRIMARY KEY (remediation_recommendation_id),
  CONSTRAINT recommendation_network_incident_id_fk FOREIGN KEY (network_incident_id) REFERENCES operations.incident (network_incident_id),
  CONSTRAINT recommendation_automation_policy_id_fk FOREIGN KEY (automation_policy_id) REFERENCES policy.policy (automation_policy_id)
)
COMMENT 'A recommendation for a specific network incident under an applicable policy.';

CREATE TABLE IF NOT EXISTS automation.automation_workflow (
  automation_workflow_id STRING NOT NULL COMMENT 'Workflow identifier',
  automation_policy_id STRING NOT NULL COMMENT 'Governing authorization policy',
  workflow_name STRING NOT NULL COMMENT 'Workflow name',
  workflow_version STRING NOT NULL COMMENT 'Published workflow version',
  workflow_state STRING NOT NULL COMMENT 'Workflow lifecycle state',
  valid_from TIMESTAMP NOT NULL COMMENT 'Beginning of the effective interval',
  valid_to TIMESTAMP COMMENT 'End of the effective interval, empty while current',
  CONSTRAINT automation_workflow_pk PRIMARY KEY (automation_workflow_id),
  CONSTRAINT automation_workflow_automation_policy_id_fk FOREIGN KEY (automation_policy_id) REFERENCES policy.policy (automation_policy_id)
)
COMMENT 'Versioned simulated network remediation workflow governed by policy.';

CREATE TABLE IF NOT EXISTS charging.rating_event (
  rated_usage_id STRING NOT NULL COMMENT 'Calculation identifier',
  mobile_usage_id STRING COMMENT 'Home-network source record',
  roaming_usage_id STRING COMMENT 'Roaming source record',
  fixed_voice_usage_id STRING COMMENT 'Fixed voice source record',
  broadband_service_id STRING COMMENT 'Broadband source service, paired with broadband_usage_date',
  broadband_usage_date DATE COMMENT 'Broadband source day',
  source_kind STRING NOT NULL COMMENT 'Source family',
  customer_facing_service_id STRING NOT NULL COMMENT 'Service used',
  product_id STRING NOT NULL COMMENT 'Product at event time',
  billing_account_id STRING NOT NULL COMMENT 'Billed account',
  usage_tariff_id STRING NOT NULL COMMENT 'Tariff effective at event time',
  usage_start TIMESTAMP NOT NULL COMMENT 'Actual usage time',
  rated_at TIMESTAMP NOT NULL COMMENT 'Calculation became available after mediation',
  quantity DOUBLE NOT NULL COMMENT 'Original quantity in tariff units',
  included_quantity DOUBLE NOT NULL COMMENT 'Quantity covered by allowance',
  chargeable_quantity DOUBLE NOT NULL COMMENT 'Quantity subject to unit price',
  expected_amount DECIMAL(12,2) NOT NULL COMMENT 'Calculated customer charge',
  rating_reason STRING NOT NULL COMMENT 'Why a charge is or is not expected',
  allowance_month DATE NOT NULL COMMENT 'Calendar month of allowance consumption',
  billing_deadline TIMESTAMP NOT NULL COMMENT 'Latest expected billing time before a missing-charge finding',
  CONSTRAINT rating_event_pk PRIMARY KEY (rated_usage_id),
  CONSTRAINT rating_event_mobile_usage_id_fk FOREIGN KEY (mobile_usage_id) REFERENCES usage.mobile_usage_record (usage_id),
  CONSTRAINT rating_event_roaming_usage_id_fk FOREIGN KEY (roaming_usage_id) REFERENCES usage.roaming_usage_record (usage_id),
  CONSTRAINT rating_event_fixed_voice_usage_id_fk FOREIGN KEY (fixed_voice_usage_id) REFERENCES usage.fixed_voice_usage_record (usage_id),
  CONSTRAINT rating_event_broadband_service_id_fk FOREIGN KEY (broadband_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT rating_event_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT rating_event_product_id_fk FOREIGN KEY (product_id) REFERENCES commercial.product (product_id),
  CONSTRAINT rating_event_billing_account_id_fk FOREIGN KEY (billing_account_id) REFERENCES commercial.billing_account (billing_account_id),
  CONSTRAINT rating_event_usage_tariff_id_fk FOREIGN KEY (usage_tariff_id) REFERENCES charging.usage_tariff (usage_tariff_id),
  CONSTRAINT rating_event_source_0_fk FOREIGN KEY (broadband_service_id, broadband_usage_date) REFERENCES usage.broadband_usage_daily (customer_facing_service_id, usage_date)
)
COMMENT 'One calculation per canonical usage record. Source references retain record-level provenance.';

CREATE TABLE IF NOT EXISTS intent.intent_goal (
  intent_goal_id STRING NOT NULL COMMENT 'Goal identifier',
  intent_target_id STRING NOT NULL COMMENT 'Target measured by this goal',
  metric_name STRING NOT NULL COMMENT 'Metric used to judge the goal',
  comparison_operator STRING NOT NULL COMMENT 'Goal succeeds at or below the threshold',
  target_value DOUBLE NOT NULL COMMENT 'Utilization threshold copied from the intent',
  valid_from TIMESTAMP NOT NULL COMMENT 'Beginning of the effective interval',
  valid_to TIMESTAMP COMMENT 'End of the effective interval, empty while current',
  CONSTRAINT intent_goal_pk PRIMARY KEY (intent_goal_id),
  CONSTRAINT intent_goal_intent_target_id_fk FOREIGN KEY (intent_target_id) REFERENCES intent.intent_target (intent_target_id)
)
COMMENT 'Measurable utilization objective for an intent target.';

CREATE TABLE IF NOT EXISTS knowledge.knowledge_source (
  knowledge_source_id STRING NOT NULL COMMENT 'Knowledge source identifier',
  automation_policy_id STRING NOT NULL COMMENT 'Policy documented by the source',
  source_type STRING NOT NULL COMMENT 'Origin of the operational guidance',
  source_uri STRING NOT NULL COMMENT 'Synthetic source location',
  source_version STRING NOT NULL COMMENT 'Published source version',
  valid_from TIMESTAMP NOT NULL COMMENT 'Beginning of the effective interval',
  valid_to TIMESTAMP COMMENT 'End of the effective interval, empty while current',
  CONSTRAINT knowledge_source_pk PRIMARY KEY (knowledge_source_id),
  CONSTRAINT knowledge_source_automation_policy_id_fk FOREIGN KEY (automation_policy_id) REFERENCES policy.policy (automation_policy_id)
)
COMMENT 'Effective operator-authored source for synthetic remediation runbooks.';

CREATE TABLE IF NOT EXISTS network.container (
  container_id STRING NOT NULL COMMENT 'Container identifier',
  kubernetes_node_id STRING NOT NULL COMMENT 'Scheduling worker',
  container_name STRING NOT NULL COMMENT 'Container workload name',
  application_type STRING NOT NULL COMMENT 'Network application role',
  cpu_limit_cores DOUBLE NOT NULL COMMENT 'CPU resource limit',
  memory_limit_mb INT NOT NULL COMMENT 'Memory resource limit',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT container_pk PRIMARY KEY (container_id),
  CONSTRAINT container_kubernetes_node_id_fk FOREIGN KEY (kubernetes_node_id) REFERENCES network.kubernetes_node (kubernetes_node_id)
)
COMMENT 'A network-application container placed on a Kubernetes worker.';

CREATE TABLE IF NOT EXISTS network.number_portability_request (
  number_portability_request_id STRING NOT NULL COMMENT 'Port request identifier',
  phone_number_id STRING NOT NULL COMMENT 'Number',
  direction STRING NOT NULL COMMENT 'In or out',
  other_carrier_partner_id STRING NOT NULL COMMENT 'Donor or recipient carrier',
  customer_id STRING COMMENT 'Customer',
  customer_facing_service_id STRING COMMENT 'Line the number belongs to',
  request_status STRING NOT NULL COMMENT 'Status',
  requested_at TIMESTAMP NOT NULL COMMENT 'Requested',
  completed_at TIMESTAMP COMMENT 'Completed',
  rejection_reason STRING COMMENT 'Why it was rejected',
  source_service_order_item_id STRING COMMENT 'Completed telephone ADD item attributed to an incoming port in the synthetic scenario. Empty for other requests',
  CONSTRAINT number_portability_request_pk PRIMARY KEY (number_portability_request_id),
  CONSTRAINT number_portability_request_phone_number_id_fk FOREIGN KEY (phone_number_id) REFERENCES network.msisdn (phone_number_id),
  CONSTRAINT number_portability_request_other_carrier_partner_id_fk FOREIGN KEY (other_carrier_partner_id) REFERENCES commercial.partner (partner_id),
  CONSTRAINT number_portability_request_customer_id_fk FOREIGN KEY (customer_id) REFERENCES commercial.customer (customer_id),
  CONSTRAINT number_portability_request_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT number_portability_request_source_service_order_item_id_fk FOREIGN KEY (source_service_order_item_id) REFERENCES service.service_order_item (service_order_item_id)
)
COMMENT 'Numbers ported in from or out to other carriers.';

CREATE TABLE IF NOT EXISTS network.ont (
  customer_premises_equipment_id STRING NOT NULL COMMENT 'Generic ONT equipment identifier',
  splitter_id STRING COMMENT 'Current serving optical splitter resolved from service access history, empty for spare equipment',
  pon_serial_number STRING NOT NULL COMMENT 'Optical equipment serial copied from inventory',
  ethernet_port_count INT NOT NULL COMMENT 'Customer-facing Ethernet ports',
  connected_at TIMESTAMP COMMENT 'Creation time of the current optical attachment, empty for spare equipment',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT ont_pk PRIMARY KEY (customer_premises_equipment_id),
  CONSTRAINT ont_customer_premises_equipment_id_fk FOREIGN KEY (customer_premises_equipment_id) REFERENCES network.customer_premises_equipment (customer_premises_equipment_id),
  CONSTRAINT ont_splitter_id_fk FOREIGN KEY (splitter_id) REFERENCES network.splitter (splitter_id)
)
COMMENT 'The optical-network-terminal subtype of actual customer-premises equipment.';

CREATE TABLE IF NOT EXISTS network.port (
  resource_port_id STRING NOT NULL COMMENT 'Port identifier',
  access_node_id STRING COMMENT 'Fixed access function hosted on this chassis, when present',
  port_number INT NOT NULL COMMENT 'Port within equipment',
  capacity_mbps DOUBLE NOT NULL COMMENT 'Provisioned capacity',
  operational_state STRING NOT NULL COMMENT 'State',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  equipment_id STRING NOT NULL COMMENT 'Chassis containing this network-facing physical port',
  card_id STRING NOT NULL COMMENT 'Installed physical line card containing the port',
  CONSTRAINT port_pk PRIMARY KEY (resource_port_id),
  CONSTRAINT port_access_node_id_fk FOREIGN KEY (access_node_id) REFERENCES network.access_node (access_node_id),
  CONSTRAINT port_equipment_id_fk FOREIGN KEY (equipment_id) REFERENCES network.equipment (equipment_id),
  CONSTRAINT port_card_id_fk FOREIGN KEY (card_id) REFERENCES network.card (card_id)
)
COMMENT 'Modeled network-facing physical ports, with chassis and card containment and an optional fixed access function.';

CREATE TABLE IF NOT EXISTS operations.customer_interaction (
  customer_interaction_id STRING NOT NULL COMMENT 'Interaction identifier',
  customer_facing_service_id STRING COMMENT 'Service discussed, when applicable',
  service_problem_id STRING COMMENT 'Network problem prompting the contact',
  party_id STRING NOT NULL COMMENT 'Who it was with',
  customer_id STRING COMMENT 'Customer, when one',
  agent_party_role_id STRING COMMENT 'Agent who handled it',
  channel STRING NOT NULL COMMENT 'Channel',
  direction STRING NOT NULL COMMENT 'Direction',
  interaction_reason STRING NOT NULL COMMENT 'Reason',
  interaction_outcome STRING NOT NULL COMMENT 'Outcome',
  started_at TIMESTAMP NOT NULL COMMENT 'Started',
  ended_at TIMESTAMP COMMENT 'Ended',
  CONSTRAINT customer_interaction_pk PRIMARY KEY (customer_interaction_id),
  CONSTRAINT customer_interaction_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT customer_interaction_service_problem_id_fk FOREIGN KEY (service_problem_id) REFERENCES service.service_problem (service_problem_id),
  CONSTRAINT customer_interaction_party_id_fk FOREIGN KEY (party_id) REFERENCES commercial.party (party_id),
  CONSTRAINT customer_interaction_customer_id_fk FOREIGN KEY (customer_id) REFERENCES commercial.customer (customer_id),
  CONSTRAINT customer_interaction_agent_party_role_id_fk FOREIGN KEY (agent_party_role_id) REFERENCES commercial.party_role (party_role_id)
)
CLUSTER BY (started_at)
COMMENT 'Every contact with a customer or prospect, any channel (SID CustomerInteraction; TMF683).';

CREATE TABLE IF NOT EXISTS policy.policy_rule (
  policy_rule_id STRING NOT NULL COMMENT 'Policy rule identifier',
  automation_policy_id STRING NOT NULL COMMENT 'Policy that owns this rule',
  rule_type STRING NOT NULL COMMENT 'Authorization condition',
  allowed_action STRING NOT NULL COMMENT 'Action permitted by the policy',
  minimum_confidence DOUBLE NOT NULL COMMENT 'Minimum recommendation confidence',
  rule_priority INT NOT NULL COMMENT 'Deterministic rule precedence',
  valid_from TIMESTAMP NOT NULL COMMENT 'Beginning of the effective interval',
  valid_to TIMESTAMP COMMENT 'End of the effective interval, empty while current',
  CONSTRAINT policy_rule_pk PRIMARY KEY (policy_rule_id),
  CONSTRAINT policy_rule_automation_policy_id_fk FOREIGN KEY (automation_policy_id) REFERENCES policy.policy (automation_policy_id)
)
COMMENT 'Executable authorization condition within an operator policy.';

CREATE TABLE IF NOT EXISTS service.cfs_rfs_relationship (
  cfs_rfs_relationship_id STRING NOT NULL COMMENT 'Relationship identifier',
  customer_facing_service_id STRING NOT NULL COMMENT 'Customer-facing service',
  resource_facing_service_id STRING NOT NULL COMMENT 'Resource-facing service it requires',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT cfs_rfs_relationship_pk PRIMARY KEY (cfs_rfs_relationship_id),
  CONSTRAINT cfs_rfs_relationship_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT cfs_rfs_relationship_resource_facing_service_id_fk FOREIGN KEY (resource_facing_service_id) REFERENCES service.resource_facing_service (resource_facing_service_id)
)
COMMENT 'Which resource-facing services each customer-facing service requires; many to many (SID CustomerFacingService requires ResourceFacingService).';

CREATE TABLE IF NOT EXISTS service.mobile_quality_sample (
  mobile_quality_sample_id STRING NOT NULL COMMENT 'Association/day evidence identity',
  mobile_serving_association_id STRING NOT NULL COMMENT 'Exact observed association',
  customer_facing_service_id STRING NOT NULL COMMENT 'Associated mobile service',
  radio_cell_id STRING NOT NULL COMMENT 'Exact observed serving cell',
  measure_date DATE NOT NULL COMMENT 'Exact radio performance day',
  window_start TIMESTAMP NOT NULL COMMENT 'Association, service and radio-day intersection start',
  window_end TIMESTAMP NOT NULL COMMENT 'Exclusive intersection end',
  observed_seconds DOUBLE NOT NULL COMMENT 'Microsecond-preserving exposure duration',
  CONSTRAINT mobile_quality_sample_pk PRIMARY KEY (mobile_quality_sample_id),
  CONSTRAINT mobile_quality_sample_mobile_serving_association_id_fk FOREIGN KEY (mobile_serving_association_id) REFERENCES service.mobile_serving_association (mobile_serving_association_id),
  CONSTRAINT mobile_quality_sample_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT mobile_quality_sample_radio_cell_id_fk FOREIGN KEY (radio_cell_id) REFERENCES network.radio_cell (radio_cell_id),
  CONSTRAINT mobile_quality_sample_source_0_fk FOREIGN KEY (radio_cell_id, measure_date) REFERENCES network.radio_cell_performance_daily (radio_cell_id, measure_date)
)
COMMENT 'Observed serving-cell exposure clipped to one service/day; cell-day metrics remain resource-level evidence.';

CREATE TABLE IF NOT EXISTS service.resource_access_history (
  resource_access_history_id STRING NOT NULL COMMENT 'Version identifier',
  resource_facing_service_id STRING NOT NULL COMMENT 'Network service',
  access_node_id STRING NOT NULL COMMENT 'Access node used during the interval',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT resource_access_history_pk PRIMARY KEY (resource_access_history_id),
  CONSTRAINT resource_access_history_resource_facing_service_id_fk FOREIGN KEY (resource_facing_service_id) REFERENCES service.resource_facing_service (resource_facing_service_id),
  CONSTRAINT resource_access_history_access_node_id_fk FOREIGN KEY (access_node_id) REFERENCES network.access_node (access_node_id)
)
COMMENT 'Effective-dated fixed access-node dependency of a resource-facing service.';

CREATE TABLE IF NOT EXISTS service.service (
  service_id STRING NOT NULL COMMENT 'Namespaced service identity',
  customer_facing_service_id STRING COMMENT 'CFS subtype source, mutually exclusive with RFS',
  resource_facing_service_id STRING COMMENT 'RFS subtype source, mutually exclusive with CFS',
  service_specification_id STRING NOT NULL COMMENT 'Declared service specification',
  service_layer STRING NOT NULL COMMENT 'Inventory subtype',
  service_status STRING NOT NULL COMMENT 'Source service lifecycle',
  valid_from TIMESTAMP NOT NULL COMMENT 'Service became effective',
  valid_to TIMESTAMP COMMENT 'Service ceased being effective',
  CONSTRAINT service_pk PRIMARY KEY (service_id),
  CONSTRAINT service_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT service_resource_facing_service_id_fk FOREIGN KEY (resource_facing_service_id) REFERENCES service.resource_facing_service (resource_facing_service_id),
  CONSTRAINT service_service_specification_id_fk FOREIGN KEY (service_specification_id) REFERENCES service.service_specification (service_specification_id)
)
COMMENT 'Service inventory supertype. Each row identifies exactly one CFS or RFS without changing subtype grain.';

CREATE TABLE IF NOT EXISTS service.service_resource_assignment (
  service_resource_assignment_id STRING NOT NULL COMMENT 'Assignment identifier',
  resource_facing_service_id STRING NOT NULL COMMENT 'Service',
  sim_card_id STRING COMMENT 'SIM, for mobile',
  customer_premises_equipment_id STRING COMMENT 'Home or business equipment',
  access_node_id STRING COMMENT 'Access node, for fixed',
  assigned_at TIMESTAMP NOT NULL COMMENT 'Assigned',
  released_at TIMESTAMP COMMENT 'Released',
  CONSTRAINT service_resource_assignment_pk PRIMARY KEY (service_resource_assignment_id),
  CONSTRAINT service_resource_assignment_resource_facing_service_id_fk FOREIGN KEY (resource_facing_service_id) REFERENCES service.resource_facing_service (resource_facing_service_id),
  CONSTRAINT service_resource_assignment_sim_card_id_fk FOREIGN KEY (sim_card_id) REFERENCES network.sim (sim_card_id),
  CONSTRAINT service_resource_assignment_customer_premises_equipment_id_fk FOREIGN KEY (customer_premises_equipment_id) REFERENCES network.customer_premises_equipment (customer_premises_equipment_id),
  CONSTRAINT service_resource_assignment_access_node_id_fk FOREIGN KEY (access_node_id) REFERENCES network.access_node (access_node_id)
)
COMMENT 'Which resources a resource-facing service uses.';

CREATE TABLE IF NOT EXISTS usage.source_observation (
  source_observation_id STRING NOT NULL COMMENT 'Delivery identifier',
  usage_id STRING NOT NULL COMMENT 'Canonical event',
  source_record_key STRING NOT NULL COMMENT 'Stable source identity for deduplication',
  event_time TIMESTAMP NOT NULL COMMENT 'Time of the business event',
  arrival_time TIMESTAMP NOT NULL COMMENT 'Arrival at mediation',
  processed_time TIMESTAMP NOT NULL COMMENT 'Processing after arrival',
  delivery_sequence INT NOT NULL COMMENT 'Delivery attempt',
  is_duplicate BOOLEAN NOT NULL COMMENT 'Another delivery of the same canonical event',
  CONSTRAINT source_observation_pk PRIMARY KEY (source_observation_id),
  CONSTRAINT source_observation_usage_id_fk FOREIGN KEY (usage_id) REFERENCES usage.mobile_usage_record (usage_id)
)
COMMENT 'Optional raw-delivery envelope for canonical mobile usage. Duplicate deliveries keep the same source identity.';

CREATE TABLE IF NOT EXISTS agentic.agent (
  agent_id STRING NOT NULL COMMENT 'Agent identifier',
  automation_workflow_id STRING NOT NULL COMMENT 'Workflow in which the agent operates',
  agent_name STRING NOT NULL COMMENT 'Agent display name',
  agent_type STRING NOT NULL COMMENT 'Distinct operational role',
  agent_state STRING NOT NULL COMMENT 'Agent lifecycle state',
  valid_from TIMESTAMP NOT NULL COMMENT 'Beginning of the effective interval',
  valid_to TIMESTAMP COMMENT 'End of the effective interval, empty while current',
  CONSTRAINT agent_pk PRIMARY KEY (agent_id),
  CONSTRAINT agent_automation_workflow_id_fk FOREIGN KEY (automation_workflow_id) REFERENCES automation.automation_workflow (automation_workflow_id)
)
COMMENT 'Simulated remediation or supervisory agent assigned to a governed workflow.';

CREATE TABLE IF NOT EXISTS ai.model_version (
  model_version_id STRING NOT NULL COMMENT 'Model version identifier',
  model_id STRING NOT NULL COMMENT 'Registered model',
  version_number INT NOT NULL COMMENT 'Published version number',
  deployment_state STRING NOT NULL COMMENT 'Deployment state',
  artifact_uri STRING NOT NULL COMMENT 'Synthetic artifact location',
  valid_from TIMESTAMP NOT NULL COMMENT 'Beginning of the effective interval',
  valid_to TIMESTAMP COMMENT 'End of the effective interval, empty while current',
  CONSTRAINT model_version_pk PRIMARY KEY (model_version_id),
  CONSTRAINT model_version_model_id_fk FOREIGN KEY (model_id) REFERENCES ai.model (model_id)
)
COMMENT 'Effective production version of a registered network model.';

CREATE TABLE IF NOT EXISTS automation.automation_action (
  remediation_execution_id STRING NOT NULL COMMENT 'Execution identifier',
  remediation_recommendation_id STRING NOT NULL COMMENT 'Recommendation acted upon',
  action_type STRING NOT NULL COMMENT 'Action taken',
  execution_status STRING NOT NULL COMMENT 'Execution result',
  executed_at TIMESTAMP NOT NULL COMMENT 'Action time',
  action_scope STRING NOT NULL COMMENT 'Network element scope of the recorded action',
  CONSTRAINT automation_action_pk PRIMARY KEY (remediation_execution_id),
  CONSTRAINT automation_action_remediation_recommendation_id_fk FOREIGN KEY (remediation_recommendation_id) REFERENCES ai.recommendation (remediation_recommendation_id)
)
COMMENT 'A simulated action taken under a policy. No external network changes are made.';

CREATE TABLE IF NOT EXISTS charging.balance_transaction (
  balance_transaction_id STRING NOT NULL COMMENT 'Ledger transaction identifier',
  prepay_balance_id STRING NOT NULL COMMENT 'Balance affected',
  balance_top_up_id STRING COMMENT 'Confirmed credit source, when applicable',
  rated_usage_id STRING COMMENT 'Usage debit source, when applicable',
  transaction_type STRING NOT NULL COMMENT 'Ledger entry semantics',
  signed_amount DECIMAL(18,4) NOT NULL COMMENT 'Positive credit or negative debit in native balance units',
  unit_of_measure STRING NOT NULL COMMENT 'Native balance unit, never summed across units',
  event_time TIMESTAMP NOT NULL COMMENT 'Credit, debit or inferred opening event time',
  is_inferred BOOLEAN NOT NULL COMMENT 'Only opening reconciliation is inferred rather than a source transaction',
  CONSTRAINT balance_transaction_pk PRIMARY KEY (balance_transaction_id),
  CONSTRAINT balance_transaction_prepay_balance_id_fk FOREIGN KEY (prepay_balance_id) REFERENCES charging.balance (prepay_balance_id),
  CONSTRAINT balance_transaction_balance_top_up_id_fk FOREIGN KEY (balance_top_up_id) REFERENCES charging.balance_top_up (balance_top_up_id),
  CONSTRAINT balance_transaction_rated_usage_id_fk FOREIGN KEY (rated_usage_id) REFERENCES charging.rating_event (rated_usage_id)
)
COMMENT 'Prepaid credits and usage debits in native balance units, with an explicitly inferred opening entry reconciling the source snapshot.';

CREATE TABLE IF NOT EXISTS intent.intent_constraint (
  intent_constraint_id STRING NOT NULL COMMENT 'Constraint identifier',
  intent_goal_id STRING NOT NULL COMMENT 'Goal constrained',
  constraint_type STRING NOT NULL COMMENT 'Safety boundary',
  maximum_seconds INT NOT NULL COMMENT 'Maximum expected action duration',
  requires_policy_authorization BOOLEAN NOT NULL COMMENT 'Whether policy approval is required',
  valid_from TIMESTAMP NOT NULL COMMENT 'Beginning of the effective interval',
  valid_to TIMESTAMP COMMENT 'End of the effective interval, empty while current',
  CONSTRAINT intent_constraint_pk PRIMARY KEY (intent_constraint_id),
  CONSTRAINT intent_constraint_intent_goal_id_fk FOREIGN KEY (intent_goal_id) REFERENCES intent.intent_goal (intent_goal_id)
)
COMMENT 'Safety boundary that limits how an intent goal can be pursued.';

CREATE TABLE IF NOT EXISTS knowledge.knowledge_object (
  knowledge_object_id STRING NOT NULL COMMENT 'Knowledge object identifier',
  knowledge_source_id STRING NOT NULL COMMENT 'Source and policy provenance',
  object_type STRING NOT NULL COMMENT 'Type of operational knowledge',
  title STRING NOT NULL COMMENT 'Knowledge object title',
  content_text STRING NOT NULL COMMENT 'Synthetic operational guidance',
  version_number INT NOT NULL COMMENT 'Knowledge object version',
  valid_from TIMESTAMP NOT NULL COMMENT 'Beginning of the effective interval',
  valid_to TIMESTAMP COMMENT 'End of the effective interval, empty while current',
  CONSTRAINT knowledge_object_pk PRIMARY KEY (knowledge_object_id),
  CONSTRAINT knowledge_object_knowledge_source_id_fk FOREIGN KEY (knowledge_source_id) REFERENCES knowledge.knowledge_source (knowledge_source_id)
)
COMMENT 'Versioned runbook or policy guide extracted from an identified knowledge source.';

CREATE TABLE IF NOT EXISTS network.interface (
  interface_id STRING NOT NULL COMMENT 'Interface identifier',
  equipment_id STRING NOT NULL COMMENT 'Owning chassis',
  resource_port_id STRING COMMENT 'Mapped physical access port when present on this chassis',
  interface_number INT NOT NULL COMMENT 'Interface position within the chassis',
  interface_type STRING NOT NULL COMMENT 'Interface medium',
  speed_mbps DOUBLE NOT NULL COMMENT 'Configured interface speed',
  mtu_bytes INT NOT NULL COMMENT 'Maximum transmission unit',
  administrative_state STRING NOT NULL COMMENT 'Administrative state',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT interface_pk PRIMARY KEY (interface_id),
  CONSTRAINT interface_equipment_id_fk FOREIGN KEY (equipment_id) REFERENCES network.equipment (equipment_id),
  CONSTRAINT interface_resource_port_id_fk FOREIGN KEY (resource_port_id) REFERENCES network.port (resource_port_id)
)
COMMENT 'An equipment interface supporting logical transport circuits.';

CREATE TABLE IF NOT EXISTS network.link (
  transport_link_id STRING NOT NULL COMMENT 'Link identifier',
  a_resource_port_id STRING NOT NULL COMMENT 'First endpoint',
  z_resource_port_id STRING NOT NULL COMMENT 'Second endpoint',
  capacity_mbps DOUBLE NOT NULL COMMENT 'Provisioned capacity',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the period this record is valid (SID TimePeriod)',
  valid_to TIMESTAMP COMMENT 'End of the period; empty while current',
  CONSTRAINT link_pk PRIMARY KEY (transport_link_id),
  CONSTRAINT link_a_resource_port_id_fk FOREIGN KEY (a_resource_port_id) REFERENCES network.port (resource_port_id),
  CONSTRAINT link_z_resource_port_id_fk FOREIGN KEY (z_resource_port_id) REFERENCES network.port (resource_port_id)
)
COMMENT 'Dated physical connectivity between ports on different access, radio, transport or compute chassis.';

CREATE TABLE IF NOT EXISTS operations.trouble_ticket (
  trouble_ticket_id STRING NOT NULL COMMENT 'Ticket identifier',
  customer_id STRING NOT NULL COMMENT 'Customer',
  customer_interaction_id STRING COMMENT 'Interaction that opened it',
  customer_facing_service_id STRING COMMENT 'Service affected',
  service_problem_id STRING COMMENT 'Service problem it is linked to',
  ticket_type STRING NOT NULL COMMENT 'Type',
  priority STRING NOT NULL COMMENT 'Priority',
  ticket_status STRING NOT NULL COMMENT 'Ticket status (TMF621)',
  resolution_code STRING COMMENT 'Resolution',
  created_at TIMESTAMP NOT NULL COMMENT 'Created',
  resolved_at TIMESTAMP COMMENT 'Resolved',
  closed_at TIMESTAMP COMMENT 'Closed',
  CONSTRAINT trouble_ticket_pk PRIMARY KEY (trouble_ticket_id),
  CONSTRAINT trouble_ticket_customer_id_fk FOREIGN KEY (customer_id) REFERENCES commercial.customer (customer_id),
  CONSTRAINT trouble_ticket_customer_interaction_id_fk FOREIGN KEY (customer_interaction_id) REFERENCES operations.customer_interaction (customer_interaction_id),
  CONSTRAINT trouble_ticket_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT trouble_ticket_service_problem_id_fk FOREIGN KEY (service_problem_id) REFERENCES service.service_problem (service_problem_id)
)
COMMENT 'A customer-reported problem tracked to resolution (SID TroubleTicket; TMF621).';

CREATE TABLE IF NOT EXISTS policy.policy_decision (
  policy_decision_id STRING NOT NULL COMMENT 'Decision identifier',
  policy_rule_id STRING NOT NULL COMMENT 'Evaluated rule',
  remediation_recommendation_id STRING NOT NULL COMMENT 'Exact incident-scoped recommendation being authorized',
  network_incident_id STRING NOT NULL COMMENT 'Same incident as the evaluated recommendation',
  decision STRING NOT NULL COMMENT 'Mode-specific authorization result',
  reason_code STRING NOT NULL COMMENT 'Policy reason',
  evaluated_at TIMESTAMP NOT NULL COMMENT 'When the authorization was evaluated',
  CONSTRAINT policy_decision_pk PRIMARY KEY (policy_decision_id),
  CONSTRAINT policy_decision_policy_rule_id_fk FOREIGN KEY (policy_rule_id) REFERENCES policy.policy_rule (policy_rule_id),
  CONSTRAINT policy_decision_remediation_recommendation_id_fk FOREIGN KEY (remediation_recommendation_id) REFERENCES ai.recommendation (remediation_recommendation_id),
  CONSTRAINT policy_decision_network_incident_id_fk FOREIGN KEY (network_incident_id) REFERENCES operations.incident (network_incident_id)
)
COMMENT 'Recorded authorization evaluation of a policy rule.';

CREATE TABLE IF NOT EXISTS revenue_assurance.reconciliation_result (
  usage_reconciliation_id STRING NOT NULL COMMENT 'Reconciliation identifier',
  rated_usage_id STRING NOT NULL COMMENT 'Calculation checked',
  as_of TIMESTAMP NOT NULL COMMENT 'Reconciliation snapshot',
  expected_amount DECIMAL(12,2) NOT NULL COMMENT 'Expected amount',
  billed_amount DECIMAL(12,2) NOT NULL COMMENT 'Sum allocated to actual bill items',
  unbilled_amount DECIMAL(12,2) NOT NULL COMMENT 'Difference',
  reconciliation_status STRING NOT NULL COMMENT 'Result at the snapshot',
  CONSTRAINT reconciliation_result_pk PRIMARY KEY (usage_reconciliation_id),
  CONSTRAINT reconciliation_result_rated_usage_id_fk FOREIGN KEY (rated_usage_id) REFERENCES charging.rating_event (rated_usage_id)
)
COMMENT 'Snapshot reconciliation against actual allocated bill items. Pending usage is distinguished from leakage.';

CREATE TABLE IF NOT EXISTS revenue_assurance.usage_charge_allocation (
  usage_charge_allocation_id STRING NOT NULL COMMENT 'Allocation identifier',
  rated_usage_id STRING NOT NULL COMMENT 'Calculated usage charge',
  applied_customer_billing_rate_id STRING NOT NULL COMMENT 'Actual bill item',
  allocated_amount DECIMAL(12,2) NOT NULL COMMENT 'Amount contributed by this usage record',
  allocated_at TIMESTAMP NOT NULL COMMENT 'When the item was billed',
  CONSTRAINT usage_charge_allocation_pk PRIMARY KEY (usage_charge_allocation_id),
  CONSTRAINT usage_charge_allocation_rated_usage_id_fk FOREIGN KEY (rated_usage_id) REFERENCES charging.rating_event (rated_usage_id),
  CONSTRAINT usage_charge_allocation_applied_customer_billing_rate_id_fk FOREIGN KEY (applied_customer_billing_rate_id) REFERENCES billing.bill_item (applied_customer_billing_rate_id)
)
COMMENT 'Allocation of many rated usage records to one aggregated customer bill item.';

CREATE TABLE IF NOT EXISTS service.service_activation_task (
  service_activation_task_id STRING NOT NULL COMMENT 'Fulfillment task identifier',
  service_order_item_id STRING NOT NULL COMMENT 'Service-order line being fulfilled',
  service_id STRING COMMENT 'Service created or changed, when identified',
  task_type STRING NOT NULL COMMENT 'Fulfillment step',
  task_sequence INT NOT NULL COMMENT 'Step sequence within the item',
  task_status STRING NOT NULL COMMENT 'State consistent with order completion',
  started_at TIMESTAMP COMMENT 'Step began',
  completed_at TIMESTAMP COMMENT 'Step ended, when complete or failed',
  source_event_time TIMESTAMP NOT NULL COMMENT 'Order event used to reconstruct task state',
  ingested_at TIMESTAMP NOT NULL COMMENT 'Fulfillment event ingestion',
  processed_at TIMESTAMP NOT NULL COMMENT 'Fulfillment event processing',
  CONSTRAINT service_activation_task_pk PRIMARY KEY (service_activation_task_id),
  CONSTRAINT service_activation_task_service_order_item_id_fk FOREIGN KEY (service_order_item_id) REFERENCES service.service_order_item (service_order_item_id),
  CONSTRAINT service_activation_task_service_id_fk FOREIGN KEY (service_id) REFERENCES service.service (service_id)
)
COMMENT 'Three sequenced fulfillment tasks per real service-order item, including incomplete and failed provisioning.';

CREATE TABLE IF NOT EXISTS service.service_quality_measurement (
  service_quality_measurement_id STRING NOT NULL COMMENT 'Metric observation identifier',
  service_id STRING NOT NULL COMMENT 'Observed CFS',
  customer_facing_service_id STRING NOT NULL COMMENT 'Original measured service',
  measure_date DATE NOT NULL COMMENT 'Source measurement day',
  metric_name STRING NOT NULL COMMENT 'Observed metric',
  metric_value DOUBLE NOT NULL COMMENT 'Measured value in the declared unit',
  unit_of_measure STRING NOT NULL COMMENT 'Metric unit',
  threshold_value DOUBLE NOT NULL COMMENT 'Reference service-quality threshold',
  breach_direction STRING NOT NULL COMMENT 'Which direction violates the threshold',
  is_breached BOOLEAN NOT NULL COMMENT 'Measurement crosses its declared threshold',
  window_start TIMESTAMP NOT NULL COMMENT 'Observation window start',
  window_end TIMESTAMP NOT NULL COMMENT 'Observation window end',
  event_time TIMESTAMP NOT NULL COMMENT 'Aggregate window completed',
  ingested_at TIMESTAMP NOT NULL COMMENT 'Telemetry aggregate ingestion',
  processed_at TIMESTAMP NOT NULL COMMENT 'Telemetry aggregate processing',
  measurement_scope STRING NOT NULL COMMENT 'Whether evidence measures the service or its serving resource context',
  service_performance_service_id STRING COMMENT 'Exact direct service/day source identity, used with measure_date',
  mobile_service_performance_daily_id STRING COMMENT 'Exact mobile proxy source, empty for direct service measurements',
  observed_seconds DOUBLE COMMENT 'Known metric exposure for a mobile proxy; unknown for fixed daily sources',
  CONSTRAINT service_quality_measurement_pk PRIMARY KEY (service_quality_measurement_id),
  CONSTRAINT service_quality_measurement_service_id_fk FOREIGN KEY (service_id) REFERENCES service.service (service_id),
  CONSTRAINT service_quality_measurement_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT service_quality_measurement_mobile_service_performance_daily_id_fk FOREIGN KEY (mobile_service_performance_daily_id) REFERENCES service.mobile_service_performance_daily (mobile_service_performance_daily_id),
  CONSTRAINT service_quality_measurement_source_0_fk FOREIGN KEY (service_performance_service_id, measure_date) REFERENCES service.service_performance_daily (customer_facing_service_id, measure_date)
)
COMMENT 'Service-level measurements and explicitly labeled serving-cell proxies, with exact source identity and metric applicability.';

CREATE TABLE IF NOT EXISTS service.service_relationship (
  service_relationship_id STRING NOT NULL COMMENT 'Relationship identifier',
  source_service_id STRING NOT NULL COMMENT 'Customer-facing service being realized',
  target_service_id STRING NOT NULL COMMENT 'Supporting resource-facing service',
  cfs_rfs_relationship_id STRING NOT NULL COMMENT 'Original many-to-many bridge',
  relationship_type STRING NOT NULL COMMENT 'Directed realization semantics',
  valid_from TIMESTAMP NOT NULL COMMENT 'Relationship effective start',
  valid_to TIMESTAMP COMMENT 'Relationship effective end',
  CONSTRAINT service_relationship_pk PRIMARY KEY (service_relationship_id),
  CONSTRAINT service_relationship_source_service_id_fk FOREIGN KEY (source_service_id) REFERENCES service.service (service_id),
  CONSTRAINT service_relationship_target_service_id_fk FOREIGN KEY (target_service_id) REFERENCES service.service (service_id),
  CONSTRAINT service_relationship_cfs_rfs_relationship_id_fk FOREIGN KEY (cfs_rfs_relationship_id) REFERENCES service.cfs_rfs_relationship (cfs_rfs_relationship_id)
)
COMMENT 'Effective-dated service realization relationships preserving the explicit CFS/RFS source bridge.';

CREATE TABLE IF NOT EXISTS usage.usage_record (
  usage_record_id STRING NOT NULL COMMENT 'Source-family-qualified canonical usage identity',
  customer_facing_service_id STRING NOT NULL COMMENT 'Service producing usage',
  product_id STRING NOT NULL COMMENT 'Product realizing that service',
  rated_usage_id STRING COMMENT 'Calculation for this canonical event, null when not rated',
  customer_id STRING NOT NULL COMMENT 'Owning customer',
  source_kind STRING NOT NULL COMMENT 'Operational source family',
  source_record_key STRING NOT NULL COMMENT 'Native source record identifier or broadband service/day key',
  mobile_usage_id STRING COMMENT 'Canonical home-network source',
  roaming_usage_id STRING COMMENT 'Canonical roaming source',
  fixed_voice_usage_id STRING COMMENT 'Canonical fixed-voice source',
  broadband_usage_date DATE COMMENT 'Broadband aggregate day paired with the service key',
  usage_type STRING NOT NULL COMMENT 'Usage semantics and grain',
  usage_status STRING NOT NULL COMMENT 'Mediation status',
  duration_seconds INT NOT NULL COMMENT 'Session or call length, zero for daily aggregates and messages',
  data_volume_mb DOUBLE NOT NULL COMMENT 'Source volume converted to MB, including both broadband directions',
  event_time TIMESTAMP NOT NULL COMMENT 'Source business event time',
  arrival_time TIMESTAMP NOT NULL COMMENT 'First observed source arrival or rating availability',
  processed_time TIMESTAMP NOT NULL COMMENT 'Processing after source arrival',
  CONSTRAINT usage_record_pk PRIMARY KEY (usage_record_id),
  CONSTRAINT usage_record_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT usage_record_product_id_fk FOREIGN KEY (product_id) REFERENCES commercial.product (product_id),
  CONSTRAINT usage_record_rated_usage_id_fk FOREIGN KEY (rated_usage_id) REFERENCES charging.rating_event (rated_usage_id),
  CONSTRAINT usage_record_customer_id_fk FOREIGN KEY (customer_id) REFERENCES commercial.customer (customer_id),
  CONSTRAINT usage_record_mobile_usage_id_fk FOREIGN KEY (mobile_usage_id) REFERENCES usage.mobile_usage_record (usage_id),
  CONSTRAINT usage_record_roaming_usage_id_fk FOREIGN KEY (roaming_usage_id) REFERENCES usage.roaming_usage_record (usage_id),
  CONSTRAINT usage_record_fixed_voice_usage_id_fk FOREIGN KEY (fixed_voice_usage_id) REFERENCES usage.fixed_voice_usage_record (usage_id),
  CONSTRAINT usage_record_source_0_fk FOREIGN KEY (customer_facing_service_id, broadband_usage_date) REFERENCES usage.broadband_usage_daily (customer_facing_service_id, usage_date)
)
COMMENT 'Canonical mediated usage identity across source families. Daily broadband rows remain aggregates, not invented sessions.';

CREATE TABLE IF NOT EXISTS agentic.agent_role (
  agent_role_id STRING NOT NULL COMMENT 'Role assignment identifier',
  agent_id STRING NOT NULL COMMENT 'Agent assigned to the role',
  role_name STRING NOT NULL COMMENT 'Role copied from the assigned agent',
  permission_scope STRING NOT NULL COMMENT 'Scope of policy-governed operational authority',
  valid_from TIMESTAMP NOT NULL COMMENT 'Beginning of the effective interval',
  valid_to TIMESTAMP COMMENT 'End of the effective interval, empty while current',
  CONSTRAINT agent_role_pk PRIMARY KEY (agent_role_id),
  CONSTRAINT agent_role_agent_id_fk FOREIGN KEY (agent_id) REFERENCES agentic.agent (agent_id)
)
COMMENT 'Effective operational role and authority of a simulated agent.';

CREATE TABLE IF NOT EXISTS ai.feature (
  feature_id STRING NOT NULL COMMENT 'Feature definition identifier',
  model_version_id STRING NOT NULL COMMENT 'Model version consuming the feature',
  feature_name STRING NOT NULL COMMENT 'Network measurement supplied to inference',
  feature_type STRING NOT NULL COMMENT 'Feature value type',
  unit_of_measure STRING NOT NULL COMMENT 'Measurement unit',
  required_feature BOOLEAN NOT NULL COMMENT 'Whether inference requires this feature',
  valid_from TIMESTAMP NOT NULL COMMENT 'Beginning of the effective interval',
  valid_to TIMESTAMP COMMENT 'End of the effective interval, empty while current',
  CONSTRAINT feature_pk PRIMARY KEY (feature_id),
  CONSTRAINT feature_model_version_id_fk FOREIGN KEY (model_version_id) REFERENCES ai.model_version (model_version_id)
)
COMMENT 'Feature definition required by a model version.';

CREATE TABLE IF NOT EXISTS ai.model_inference (
  model_inference_id STRING NOT NULL COMMENT 'Inference identifier',
  remediation_recommendation_id STRING NOT NULL COMMENT 'Recommendation assessed by this inference',
  model_version_id STRING NOT NULL COMMENT 'Version active for the applicable policy',
  network_incident_id STRING NOT NULL COMMENT 'Operational incident being assessed',
  observed_utilization_pct DOUBLE NOT NULL COMMENT 'Simulated pre-action utilization feature, independently sampled without telemetry provenance',
  predicted_utilization_pct DOUBLE NOT NULL COMMENT 'Bounded synthetic action response estimated from the simulated utilization feature',
  confidence DOUBLE NOT NULL COMMENT 'Synthetic recommendation confidence retained without a calibration claim',
  inference_state STRING NOT NULL COMMENT 'Inference execution state',
  latency_ms INT NOT NULL COMMENT 'Simulated model response time',
  inferred_at TIMESTAMP NOT NULL COMMENT 'Time the recommendation was assessed',
  CONSTRAINT model_inference_pk PRIMARY KEY (model_inference_id),
  CONSTRAINT model_inference_remediation_recommendation_id_fk FOREIGN KEY (remediation_recommendation_id) REFERENCES ai.recommendation (remediation_recommendation_id),
  CONSTRAINT model_inference_model_version_id_fk FOREIGN KEY (model_version_id) REFERENCES ai.model_version (model_version_id),
  CONSTRAINT model_inference_network_incident_id_fk FOREIGN KEY (network_incident_id) REFERENCES operations.incident (network_incident_id)
)
COMMENT 'Incident-scoped model inference with version and observed feature evidence.';

CREATE TABLE IF NOT EXISTS billing.adjustment (
  customer_bill_adjustment_id STRING NOT NULL COMMENT 'Adjustment identifier',
  billing_account_id STRING NOT NULL COMMENT 'Billing account',
  customer_bill_id STRING COMMENT 'Bill adjusted',
  trouble_ticket_id STRING COMMENT 'Ticket that led to it',
  adjustment_type STRING NOT NULL COMMENT 'Type',
  amount DECIMAL(12,2) NOT NULL COMMENT 'Amount',
  created_at TIMESTAMP NOT NULL COMMENT 'Created',
  CONSTRAINT adjustment_pk PRIMARY KEY (customer_bill_adjustment_id),
  CONSTRAINT adjustment_billing_account_id_fk FOREIGN KEY (billing_account_id) REFERENCES commercial.billing_account (billing_account_id),
  CONSTRAINT adjustment_customer_bill_id_fk FOREIGN KEY (customer_bill_id) REFERENCES billing.customer_bill (customer_bill_id),
  CONSTRAINT adjustment_trouble_ticket_id_fk FOREIGN KEY (trouble_ticket_id) REFERENCES operations.trouble_ticket (trouble_ticket_id)
)
COMMENT 'Credits and debits after a bill: disputes, goodwill, outage credits.';

CREATE TABLE IF NOT EXISTS intent.intent_execution (
  intent_execution_id STRING NOT NULL COMMENT 'Intent execution identifier',
  remediation_execution_id STRING NOT NULL COMMENT 'Action implementing the goal',
  network_intent_id STRING NOT NULL COMMENT 'Intent being pursued',
  intent_goal_id STRING NOT NULL COMMENT 'Goal evaluated by the execution',
  execution_state STRING NOT NULL COMMENT 'State copied from the actual action record',
  started_at TIMESTAMP NOT NULL COMMENT 'Time the simulated action began',
  CONSTRAINT intent_execution_pk PRIMARY KEY (intent_execution_id),
  CONSTRAINT intent_execution_remediation_execution_id_fk FOREIGN KEY (remediation_execution_id) REFERENCES automation.automation_action (remediation_execution_id),
  CONSTRAINT intent_execution_network_intent_id_fk FOREIGN KEY (network_intent_id) REFERENCES intent.intent (network_intent_id),
  CONSTRAINT intent_execution_intent_goal_id_fk FOREIGN KEY (intent_goal_id) REFERENCES intent.intent_goal (intent_goal_id)
)
COMMENT 'Execution of an intent goal through a recorded simulated action.';

CREATE TABLE IF NOT EXISTS intent.intent_outcome (
  remediation_outcome_id STRING NOT NULL COMMENT 'Outcome identifier',
  remediation_execution_id STRING NOT NULL COMMENT 'Action measured',
  before_utilization_pct DOUBLE NOT NULL COMMENT 'Before action',
  after_utilization_pct DOUBLE NOT NULL COMMENT 'After action',
  objective_met BOOLEAN NOT NULL COMMENT 'Whether the measured target was achieved',
  measured_at TIMESTAMP NOT NULL COMMENT 'Measurement time',
  CONSTRAINT intent_outcome_pk PRIMARY KEY (remediation_outcome_id),
  CONSTRAINT intent_outcome_remediation_execution_id_fk FOREIGN KEY (remediation_execution_id) REFERENCES automation.automation_action (remediation_execution_id)
)
COMMENT 'Observed before/after metric for a simulated action, including unsuccessful actions.';

CREATE TABLE IF NOT EXISTS knowledge.knowledge_relationship (
  knowledge_relationship_id STRING NOT NULL COMMENT 'Knowledge relationship identifier',
  source_knowledge_object_id STRING NOT NULL COMMENT 'Runbook that cites the guide',
  target_knowledge_object_id STRING NOT NULL COMMENT 'Distinct guide from the same source',
  relationship_type STRING NOT NULL COMMENT 'Meaning of the knowledge relationship',
  valid_from TIMESTAMP NOT NULL COMMENT 'Beginning of the effective interval',
  valid_to TIMESTAMP COMMENT 'End of the effective interval, empty while current',
  CONSTRAINT knowledge_relationship_pk PRIMARY KEY (knowledge_relationship_id),
  CONSTRAINT knowledge_relationship_source_knowledge_object_id_fk FOREIGN KEY (source_knowledge_object_id) REFERENCES knowledge.knowledge_object (knowledge_object_id),
  CONSTRAINT knowledge_relationship_target_knowledge_object_id_fk FOREIGN KEY (target_knowledge_object_id) REFERENCES knowledge.knowledge_object (knowledge_object_id)
)
COMMENT 'Explicit relationship from a remediation runbook to its policy guide.';

CREATE TABLE IF NOT EXISTS network.circuit (
  circuit_id STRING NOT NULL COMMENT 'Logical circuit identifier',
  transport_link_id STRING NOT NULL COMMENT 'Underlying physical link',
  a_interface_id STRING NOT NULL COMMENT 'Interface on the first endpoint chassis',
  z_interface_id STRING NOT NULL COMMENT 'Interface on the second endpoint chassis',
  capacity_mbps DOUBLE NOT NULL COMMENT 'Committed circuit capacity',
  circuit_type STRING NOT NULL COMMENT 'Logical transport product',
  protection_type STRING NOT NULL COMMENT 'Protection provided by this single-link circuit',
  valid_from TIMESTAMP NOT NULL COMMENT 'Start of the effective inventory interval',
  valid_to TIMESTAMP COMMENT 'End of the effective inventory interval, empty while current',
  CONSTRAINT circuit_pk PRIMARY KEY (circuit_id),
  CONSTRAINT circuit_transport_link_id_fk FOREIGN KEY (transport_link_id) REFERENCES network.link (transport_link_id),
  CONSTRAINT circuit_a_interface_id_fk FOREIGN KEY (a_interface_id) REFERENCES network.interface (interface_id),
  CONSTRAINT circuit_z_interface_id_fk FOREIGN KEY (z_interface_id) REFERENCES network.interface (interface_id)
)
COMMENT 'A provisioned logical circuit whose endpoints terminate the existing physical link.';

CREATE TABLE IF NOT EXISTS operations.nps_survey (
  customer_survey_response_id STRING NOT NULL COMMENT 'Response identifier',
  customer_id STRING NOT NULL COMMENT 'Customer',
  customer_interaction_id STRING COMMENT 'Interaction surveyed',
  survey_type STRING NOT NULL COMMENT 'Survey type',
  score INT NOT NULL COMMENT 'Score',
  responded_at TIMESTAMP NOT NULL COMMENT 'Answered',
  trouble_ticket_id STRING COMMENT 'Exact resolved ticket for post-resolution CSAT, empty for contact surveys',
  CONSTRAINT nps_survey_pk PRIMARY KEY (customer_survey_response_id),
  CONSTRAINT nps_survey_customer_id_fk FOREIGN KEY (customer_id) REFERENCES commercial.customer (customer_id),
  CONSTRAINT nps_survey_customer_interaction_id_fk FOREIGN KEY (customer_interaction_id) REFERENCES operations.customer_interaction (customer_interaction_id),
  CONSTRAINT nps_survey_trouble_ticket_id_fk FOREIGN KEY (trouble_ticket_id) REFERENCES operations.trouble_ticket (trouble_ticket_id)
)
COMMENT 'Survey answers: NPS, CSAT and effort scores. Contact-linked answers measure contact experience. Ticket-linked CSAT measures a known completed outcome.';

CREATE TABLE IF NOT EXISTS operations.trouble_ticket_status_history (
  trouble_ticket_status_change_id STRING NOT NULL COMMENT 'Change identifier',
  trouble_ticket_id STRING NOT NULL COMMENT 'Ticket',
  ticket_status STRING NOT NULL COMMENT 'New status (TMF621)',
  changed_at TIMESTAMP NOT NULL COMMENT 'Changed',
  CONSTRAINT trouble_ticket_status_history_pk PRIMARY KEY (trouble_ticket_status_change_id),
  CONSTRAINT trouble_ticket_status_history_trouble_ticket_id_fk FOREIGN KEY (trouble_ticket_id) REFERENCES operations.trouble_ticket (trouble_ticket_id)
)
COMMENT 'Every status change of a trouble ticket.';

CREATE TABLE IF NOT EXISTS operations.work_order (
  work_order_id STRING NOT NULL COMMENT 'Work order identifier',
  customer_facing_service_id STRING COMMENT 'Service receiving field work',
  customer_premises_equipment_id STRING COMMENT 'Equipment installed at work time',
  work_order_type STRING NOT NULL COMMENT 'Type',
  service_order_id STRING COMMENT 'Service order, for installs',
  trouble_ticket_id STRING COMMENT 'Ticket, for repairs',
  geographic_address_id STRING COMMENT 'Customer address',
  cell_site_id STRING COMMENT 'Site, for site work',
  work_order_status STRING NOT NULL COMMENT 'Work order state (TMF697)',
  outcome_code STRING COMMENT 'Outcome',
  created_at TIMESTAMP NOT NULL COMMENT 'Created',
  completed_at TIMESTAMP COMMENT 'Completed',
  CONSTRAINT work_order_pk PRIMARY KEY (work_order_id),
  CONSTRAINT work_order_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT work_order_customer_premises_equipment_id_fk FOREIGN KEY (customer_premises_equipment_id) REFERENCES network.customer_premises_equipment (customer_premises_equipment_id),
  CONSTRAINT work_order_service_order_id_fk FOREIGN KEY (service_order_id) REFERENCES service.service_order (service_order_id),
  CONSTRAINT work_order_trouble_ticket_id_fk FOREIGN KEY (trouble_ticket_id) REFERENCES operations.trouble_ticket (trouble_ticket_id),
  CONSTRAINT work_order_geographic_address_id_fk FOREIGN KEY (geographic_address_id) REFERENCES reference.geographic_address (geographic_address_id),
  CONSTRAINT work_order_cell_site_id_fk FOREIGN KEY (cell_site_id) REFERENCES network.site (cell_site_id)
)
COMMENT 'Field work: installs, repairs, disconnects, site maintenance (SID WorkOrder).';

CREATE TABLE IF NOT EXISTS policy.policy_exception (
  policy_exception_id STRING NOT NULL COMMENT 'Exception identifier',
  policy_decision_id STRING NOT NULL COMMENT 'Denied decision',
  exception_type STRING NOT NULL COMMENT 'Reason an action cannot run automatically',
  exception_state STRING NOT NULL COMMENT 'Review state',
  raised_at TIMESTAMP NOT NULL COMMENT 'Time the exception was recorded',
  CONSTRAINT policy_exception_pk PRIMARY KEY (policy_exception_id),
  CONSTRAINT policy_exception_policy_decision_id_fk FOREIGN KEY (policy_decision_id) REFERENCES policy.policy_decision (policy_decision_id)
)
COMMENT 'Denied automatic execution retained as a policy exception for review.';

CREATE TABLE IF NOT EXISTS revenue_assurance.leakage_case (
  leakage_case_id STRING NOT NULL COMMENT 'Revenue leakage case identifier',
  usage_reconciliation_id STRING NOT NULL COMMENT 'Independent expected-versus-billed result',
  rated_usage_id STRING NOT NULL COMMENT 'Rated source usage',
  usage_record_id STRING NOT NULL COMMENT 'Canonical mediated usage identity',
  product_id STRING NOT NULL COMMENT 'Revenue-bearing product',
  billing_account_id STRING NOT NULL COMMENT 'Account exposed to missed billing',
  leakage_type STRING NOT NULL COMMENT 'Evidence-backed leakage category',
  case_status STRING NOT NULL COMMENT 'Detected cases have no invented recovery',
  severity STRING NOT NULL COMMENT 'Financial triage based on outstanding amount',
  expected_amount DECIMAL(12,2) NOT NULL COMMENT 'Rated amount expected',
  billed_amount DECIMAL(12,2) NOT NULL COMMENT 'Actual amount allocated',
  leakage_amount DECIMAL(12,2) NOT NULL COMMENT 'Unbilled source amount',
  detected_at TIMESTAMP NOT NULL COMMENT 'Reconciliation detection snapshot',
  CONSTRAINT leakage_case_pk PRIMARY KEY (leakage_case_id),
  CONSTRAINT leakage_case_usage_reconciliation_id_fk FOREIGN KEY (usage_reconciliation_id) REFERENCES revenue_assurance.reconciliation_result (usage_reconciliation_id),
  CONSTRAINT leakage_case_rated_usage_id_fk FOREIGN KEY (rated_usage_id) REFERENCES charging.rating_event (rated_usage_id),
  CONSTRAINT leakage_case_usage_record_id_fk FOREIGN KEY (usage_record_id) REFERENCES usage.usage_record (usage_record_id),
  CONSTRAINT leakage_case_product_id_fk FOREIGN KEY (product_id) REFERENCES commercial.product (product_id),
  CONSTRAINT leakage_case_billing_account_id_fk FOREIGN KEY (billing_account_id) REFERENCES commercial.billing_account (billing_account_id)
)
COMMENT 'Detected missing-charge cases backed by reconciliation results, canonical usage and actual rating evidence.';

CREATE TABLE IF NOT EXISTS service.service_degradation_event (
  service_degradation_event_id STRING NOT NULL COMMENT 'Degradation event identifier',
  service_id STRING NOT NULL COMMENT 'Affected customer-facing service',
  customer_facing_service_id STRING NOT NULL COMMENT 'Service source identity',
  service_quality_measurement_id STRING COMMENT 'Breached measurement, when observed',
  service_problem_id STRING COMMENT 'Correlated source service problem',
  network_incident_id STRING COMMENT 'Underlying incident, when known',
  event_type STRING NOT NULL COMMENT 'Source of the degradation',
  impact_level STRING NOT NULL COMMENT 'Observed or source impact',
  detected_at TIMESTAMP NOT NULL COMMENT 'Detection event time',
  resolved_at TIMESTAMP COMMENT 'Resolution or end of the observed daily breach window',
  ingested_at TIMESTAMP NOT NULL COMMENT 'Event arrival',
  processed_at TIMESTAMP NOT NULL COMMENT 'Event processing',
  CONSTRAINT service_degradation_event_pk PRIMARY KEY (service_degradation_event_id),
  CONSTRAINT service_degradation_event_service_id_fk FOREIGN KEY (service_id) REFERENCES service.service (service_id),
  CONSTRAINT service_degradation_event_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT service_degradation_event_service_quality_measurement_id_fk FOREIGN KEY (service_quality_measurement_id) REFERENCES service.service_quality_measurement (service_quality_measurement_id),
  CONSTRAINT service_degradation_event_service_problem_id_fk FOREIGN KEY (service_problem_id) REFERENCES service.service_problem (service_problem_id),
  CONSTRAINT service_degradation_event_network_incident_id_fk FOREIGN KEY (network_incident_id) REFERENCES operations.incident (network_incident_id)
)
COMMENT 'Recorded quality breaches and source service problems, with optional measured and incident evidence.';

CREATE TABLE IF NOT EXISTS service.service_dependency (
  service_dependency_id STRING NOT NULL COMMENT 'Dependency identifier',
  dependent_service_id STRING NOT NULL COMMENT 'Service whose delivery depends on the supporting service',
  supporting_service_id STRING NOT NULL COMMENT 'Required resource-facing service',
  service_relationship_id STRING NOT NULL COMMENT 'Canonical realization bridge',
  dependency_type STRING NOT NULL COMMENT 'Direction and business meaning',
  is_mandatory BOOLEAN NOT NULL COMMENT 'Required dependency rather than optional relationship',
  valid_from TIMESTAMP NOT NULL COMMENT 'Dependency effective start',
  valid_to TIMESTAMP COMMENT 'Dependency effective end',
  CONSTRAINT service_dependency_pk PRIMARY KEY (service_dependency_id),
  CONSTRAINT service_dependency_dependent_service_id_fk FOREIGN KEY (dependent_service_id) REFERENCES service.service (service_id),
  CONSTRAINT service_dependency_supporting_service_id_fk FOREIGN KEY (supporting_service_id) REFERENCES service.service (service_id),
  CONSTRAINT service_dependency_service_relationship_id_fk FOREIGN KEY (service_relationship_id) REFERENCES service.service_relationship (service_relationship_id)
)
COMMENT 'Dated dependency edges for impact propagation from a supporting RFS to dependent CFSs.';

CREATE TABLE IF NOT EXISTS service.service_hierarchy (
  service_hierarchy_id STRING NOT NULL COMMENT 'Decomposition edge identifier',
  parent_service_id STRING NOT NULL COMMENT 'Parent CFS',
  child_service_id STRING NOT NULL COMMENT 'Child RFS',
  service_relationship_id STRING NOT NULL COMMENT 'Realization edge',
  hierarchy_type STRING NOT NULL COMMENT 'Hierarchy semantics',
  hierarchy_depth INT NOT NULL COMMENT 'One explicit decomposition step',
  valid_from TIMESTAMP NOT NULL COMMENT 'Edge effective start',
  valid_to TIMESTAMP COMMENT 'Edge effective end',
  CONSTRAINT service_hierarchy_pk PRIMARY KEY (service_hierarchy_id),
  CONSTRAINT service_hierarchy_parent_service_id_fk FOREIGN KEY (parent_service_id) REFERENCES service.service (service_id),
  CONSTRAINT service_hierarchy_child_service_id_fk FOREIGN KEY (child_service_id) REFERENCES service.service (service_id),
  CONSTRAINT service_hierarchy_service_relationship_id_fk FOREIGN KEY (service_relationship_id) REFERENCES service.service_relationship (service_relationship_id)
)
COMMENT 'Service decomposition edges. Customer-facing parents are realized by resource-facing children.';

CREATE TABLE IF NOT EXISTS usage.data_session (
  data_session_id STRING NOT NULL COMMENT 'Data-session detail identifier',
  usage_record_id STRING NOT NULL COMMENT 'Canonical usage event',
  radio_cell_id STRING COMMENT 'Serving cell for home-network sessions',
  sim_card_id STRING COMMENT 'SIM for home-network sessions',
  session_start TIMESTAMP NOT NULL COMMENT 'Session event time',
  session_end TIMESTAMP NOT NULL COMMENT 'Session end from source duration',
  total_volume_mb DOUBLE NOT NULL COMMENT 'Source session volume',
  is_roaming BOOLEAN NOT NULL COMMENT 'Session on a visited network',
  CONSTRAINT data_session_pk PRIMARY KEY (data_session_id),
  CONSTRAINT data_session_usage_record_id_fk FOREIGN KEY (usage_record_id) REFERENCES usage.usage_record (usage_record_id),
  CONSTRAINT data_session_radio_cell_id_fk FOREIGN KEY (radio_cell_id) REFERENCES network.radio_cell (radio_cell_id),
  CONSTRAINT data_session_sim_card_id_fk FOREIGN KEY (sim_card_id) REFERENCES network.sim (sim_card_id)
)
COMMENT 'Individual mobile and roaming data-session detail. Broadband daily aggregates are intentionally excluded.';

CREATE TABLE IF NOT EXISTS usage.message_detail (
  message_detail_id STRING NOT NULL COMMENT 'Message detail identifier',
  usage_record_id STRING NOT NULL COMMENT 'Canonical source usage',
  message_type STRING NOT NULL COMMENT 'Message technology',
  sent_at TIMESTAMP NOT NULL COMMENT 'Source message event time',
  destination_type STRING COMMENT 'Source destination classification, when known',
  message_count INT NOT NULL COMMENT 'One message per source event',
  is_roaming BOOLEAN NOT NULL COMMENT 'Message on a visited network',
  CONSTRAINT message_detail_pk PRIMARY KEY (message_detail_id),
  CONSTRAINT message_detail_usage_record_id_fk FOREIGN KEY (usage_record_id) REFERENCES usage.usage_record (usage_record_id)
)
COMMENT 'SMS and MMS detail with one row per canonical message record.';

CREATE TABLE IF NOT EXISTS usage.roaming_event (
  roaming_event_id STRING NOT NULL COMMENT 'Roaming event identifier',
  usage_record_id STRING NOT NULL COMMENT 'Canonical roaming usage',
  roaming_usage_id STRING NOT NULL COMMENT 'Original roaming source',
  visited_partner_id STRING NOT NULL COMMENT 'Visited operator',
  visited_country_code STRING NOT NULL COMMENT 'ISO country of visited network',
  event_type STRING NOT NULL COMMENT 'Roaming usage category',
  event_time TIMESTAMP NOT NULL COMMENT 'Source usage event time',
  wholesale_charge DECIMAL(12,2) NOT NULL COMMENT 'Source wholesale charge in USD',
  arrival_time TIMESTAMP NOT NULL COMMENT 'First mediated availability',
  processed_time TIMESTAMP NOT NULL COMMENT 'Processing availability',
  CONSTRAINT roaming_event_pk PRIMARY KEY (roaming_event_id),
  CONSTRAINT roaming_event_usage_record_id_fk FOREIGN KEY (usage_record_id) REFERENCES usage.usage_record (usage_record_id),
  CONSTRAINT roaming_event_roaming_usage_id_fk FOREIGN KEY (roaming_usage_id) REFERENCES usage.roaming_usage_record (usage_id),
  CONSTRAINT roaming_event_visited_partner_id_fk FOREIGN KEY (visited_partner_id) REFERENCES commercial.partner (partner_id)
)
COMMENT 'Usage-level roaming events with visited operator, country and wholesale charge evidence.';

CREATE TABLE IF NOT EXISTS usage.voice_call_detail (
  voice_call_detail_id STRING NOT NULL COMMENT 'Voice detail identifier',
  usage_record_id STRING NOT NULL COMMENT 'Canonical usage event',
  call_start TIMESTAMP NOT NULL COMMENT 'Call event time',
  call_end TIMESTAMP NOT NULL COMMENT 'Call end from source duration',
  duration_seconds INT NOT NULL COMMENT 'Call duration',
  destination_type STRING COMMENT 'Original mobile destination or fixed call classification',
  called_country_code STRING COMMENT 'Known destination country for fixed calls',
  is_roaming BOOLEAN NOT NULL COMMENT 'Call on a visited network',
  CONSTRAINT voice_call_detail_pk PRIMARY KEY (voice_call_detail_id),
  CONSTRAINT voice_call_detail_usage_record_id_fk FOREIGN KEY (usage_record_id) REFERENCES usage.usage_record (usage_record_id)
)
COMMENT 'Voice call detail across mobile, fixed and roaming sources with retained source-specific destination semantics.';

CREATE TABLE IF NOT EXISTS agentic.agent_task (
  agent_task_id STRING NOT NULL COMMENT 'Task identifier',
  model_inference_id STRING NOT NULL COMMENT 'Inference examined by the agent',
  agent_id STRING NOT NULL COMMENT 'Remediation agent for the same workflow policy',
  network_incident_id STRING NOT NULL COMMENT 'Same incident as the inference',
  task_type STRING NOT NULL COMMENT 'Work performed by the agent',
  task_state STRING NOT NULL COMMENT 'Assessment completion state',
  created_at TIMESTAMP NOT NULL COMMENT 'Time the inference was assigned for assessment',
  CONSTRAINT agent_task_pk PRIMARY KEY (agent_task_id),
  CONSTRAINT agent_task_model_inference_id_fk FOREIGN KEY (model_inference_id) REFERENCES ai.model_inference (model_inference_id),
  CONSTRAINT agent_task_agent_id_fk FOREIGN KEY (agent_id) REFERENCES agentic.agent (agent_id),
  CONSTRAINT agent_task_network_incident_id_fk FOREIGN KEY (network_incident_id) REFERENCES operations.incident (network_incident_id)
)
COMMENT 'Incident assessment task connected to a specific inference and responsible agent.';

CREATE TABLE IF NOT EXISTS ai.prediction (
  prediction_id STRING NOT NULL COMMENT 'Prediction identifier',
  model_inference_id STRING NOT NULL COMMENT 'Inference that produced this prediction',
  metric_name STRING NOT NULL COMMENT 'Predicted metric',
  predicted_value DOUBLE NOT NULL COMMENT 'Prediction copied from the inference output',
  confidence DOUBLE NOT NULL COMMENT 'Confidence copied from the inference',
  predicted_at TIMESTAMP NOT NULL COMMENT 'Time the prediction became available',
  CONSTRAINT prediction_pk PRIMARY KEY (prediction_id),
  CONSTRAINT prediction_model_inference_id_fk FOREIGN KEY (model_inference_id) REFERENCES ai.model_inference (model_inference_id)
)
COMMENT 'Structured utilization prediction emitted by one recorded model inference.';

CREATE TABLE IF NOT EXISTS automation.closed_loop (
  closed_loop_id STRING NOT NULL COMMENT 'Closed-loop instance identifier',
  remediation_outcome_id STRING NOT NULL COMMENT 'Observed result of the action',
  automation_workflow_id STRING NOT NULL COMMENT 'Workflow used',
  loop_state STRING NOT NULL COMMENT 'Whether the measured intent target was achieved',
  objective_met BOOLEAN NOT NULL COMMENT 'Result copied from the measured outcome',
  completed_at TIMESTAMP NOT NULL COMMENT 'Time the loop result became available',
  CONSTRAINT closed_loop_pk PRIMARY KEY (closed_loop_id),
  CONSTRAINT closed_loop_remediation_outcome_id_fk FOREIGN KEY (remediation_outcome_id) REFERENCES intent.intent_outcome (remediation_outcome_id),
  CONSTRAINT closed_loop_automation_workflow_id_fk FOREIGN KEY (automation_workflow_id) REFERENCES automation.automation_workflow (automation_workflow_id)
)
COMMENT 'Measured closure or escalation of an intent remediation cycle.';

CREATE TABLE IF NOT EXISTS automation.decision_record (
  decision_record_id STRING NOT NULL COMMENT 'Automation decision identifier',
  remediation_execution_id STRING NOT NULL COMMENT 'Action whose authority is recorded',
  policy_decision_id STRING NOT NULL COMMENT 'Authorizing policy decision',
  intent_execution_id STRING NOT NULL COMMENT 'Execution context for the same action',
  decision STRING NOT NULL COMMENT 'Recorded action authority',
  decided_at TIMESTAMP NOT NULL COMMENT 'Time the action was initiated',
  CONSTRAINT decision_record_pk PRIMARY KEY (decision_record_id),
  CONSTRAINT decision_record_remediation_execution_id_fk FOREIGN KEY (remediation_execution_id) REFERENCES automation.automation_action (remediation_execution_id),
  CONSTRAINT decision_record_policy_decision_id_fk FOREIGN KEY (policy_decision_id) REFERENCES policy.policy_decision (policy_decision_id),
  CONSTRAINT decision_record_intent_execution_id_fk FOREIGN KEY (intent_execution_id) REFERENCES intent.intent_execution (intent_execution_id)
)
COMMENT 'Policy and intent execution evidence for a simulated automation action.';

CREATE TABLE IF NOT EXISTS billing.account_credit_event (
  account_credit_event_id STRING NOT NULL COMMENT 'Deterministic noncash ledger event identifier',
  billing_account_id STRING NOT NULL COMMENT 'Owner of the credit wallet',
  customer_bill_adjustment_id STRING NOT NULL COMMENT 'Original posted credit adjustment',
  customer_bill_id STRING COMMENT 'Bill affected by an allocation or release',
  event_type STRING NOT NULL COMMENT 'Wallet funding, debt allocation, released allocation or reversed credit',
  amount DECIMAL(12,2) NOT NULL COMMENT 'Signed change to the account credit wallet, in USD',
  posted_at TIMESTAMP NOT NULL COMMENT 'Time the noncash ledger event becomes effective',
  CONSTRAINT account_credit_event_pk PRIMARY KEY (account_credit_event_id),
  CONSTRAINT account_credit_event_billing_account_id_fk FOREIGN KEY (billing_account_id) REFERENCES commercial.billing_account (billing_account_id),
  CONSTRAINT account_credit_event_customer_bill_adjustment_id_fk FOREIGN KEY (customer_bill_adjustment_id) REFERENCES billing.adjustment (customer_bill_adjustment_id),
  CONSTRAINT account_credit_event_customer_bill_id_fk FOREIGN KEY (customer_bill_id) REFERENCES billing.customer_bill (customer_bill_id)
)
COMMENT 'Noncash credit funding, application, release and reversal events. Positive amounts fund the account wallet; negative amounts consume it. Cash payments remain separate.';

CREATE TABLE IF NOT EXISTS commercial.sla_violation (
  sla_violation_id STRING NOT NULL COMMENT 'Violation identifier',
  service_level_agreement_id STRING NOT NULL COMMENT 'SLA',
  customer_facing_service_id STRING NOT NULL COMMENT 'Exact service covered by the owning customer agreement',
  period_start DATE NOT NULL COMMENT 'Measurement period start',
  period_end DATE NOT NULL COMMENT 'Measurement period end',
  measured_value DOUBLE NOT NULL COMMENT 'Measured value',
  credit_amount DECIMAL(12,2) COMMENT 'Capped contractual credit calculation, empty when no observed billed basis exists',
  customer_bill_adjustment_id STRING COMMENT 'Explicitly posted adjustment for this exact breach, empty while unposted',
  service_quality_measurement_id STRING COMMENT 'Exact daily quality evidence, empty for repair evidence',
  network_incident_impact_id STRING COMMENT 'Exact resolved outage evidence, empty for quality evidence',
  evidence_type STRING NOT NULL COMMENT 'Source used to evaluate this breach',
  window_start TIMESTAMP NOT NULL COMMENT 'Beginning of the source observation interval',
  window_end TIMESTAMP NOT NULL COMMENT 'Exclusive end of the source observation interval',
  credit_month DATE NOT NULL COMMENT 'Month of the daily quality observation or completed repair',
  credit_status STRING NOT NULL COMMENT 'Accrual valuation state, separate from whether a calculated credit has been posted',
  credit_basis_amount DECIMAL(12,2) COMMENT 'Observed recurring product charges allocated equally among covered active services in the month',
  posting_status STRING COMMENT 'Whether this calculated credit was explicitly posted to the account',
  posted_at TIMESTAMP COMMENT 'Credit posting time after observation and billed-basis availability',
  CONSTRAINT sla_violation_pk PRIMARY KEY (sla_violation_id),
  CONSTRAINT sla_violation_service_level_agreement_id_fk FOREIGN KEY (service_level_agreement_id) REFERENCES commercial.service_level_agreement (service_level_agreement_id),
  CONSTRAINT sla_violation_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT sla_violation_customer_bill_adjustment_id_fk FOREIGN KEY (customer_bill_adjustment_id) REFERENCES billing.adjustment (customer_bill_adjustment_id),
  CONSTRAINT sla_violation_service_quality_measurement_id_fk FOREIGN KEY (service_quality_measurement_id) REFERENCES service.service_quality_measurement (service_quality_measurement_id),
  CONSTRAINT sla_violation_network_incident_impact_id_fk FOREIGN KEY (network_incident_impact_id) REFERENCES operations.incident_impact (network_incident_impact_id)
)
COMMENT 'One observed daily quality breach or completed outage repair breach, with source evidence, capped contractual credit calculation and optional posting lineage.';

CREATE TABLE IF NOT EXISTS knowledge.knowledge_evidence (
  knowledge_evidence_id STRING NOT NULL COMMENT 'Evidence identifier',
  model_inference_id STRING NOT NULL COMMENT 'Model assessment supported by the evidence',
  knowledge_object_id STRING NOT NULL COMMENT 'Runbook applicable to the same policy',
  network_incident_id STRING NOT NULL COMMENT 'Same incident examined by the inference',
  evidence_type STRING NOT NULL COMMENT 'Evidence class',
  relevance_score DOUBLE NOT NULL COMMENT 'Synthetic evidence relevance',
  captured_at TIMESTAMP NOT NULL COMMENT 'Time the evidence was attached',
  CONSTRAINT knowledge_evidence_pk PRIMARY KEY (knowledge_evidence_id),
  CONSTRAINT knowledge_evidence_model_inference_id_fk FOREIGN KEY (model_inference_id) REFERENCES ai.model_inference (model_inference_id),
  CONSTRAINT knowledge_evidence_knowledge_object_id_fk FOREIGN KEY (knowledge_object_id) REFERENCES knowledge.knowledge_object (knowledge_object_id),
  CONSTRAINT knowledge_evidence_network_incident_id_fk FOREIGN KEY (network_incident_id) REFERENCES operations.incident (network_incident_id)
)
COMMENT 'Runbook evidence supporting an incident-scoped model assessment.';

CREATE TABLE IF NOT EXISTS operations.appointment (
  appointment_id STRING NOT NULL COMMENT 'Appointment identifier',
  work_order_id STRING NOT NULL COMMENT 'Work order',
  technician_id STRING COMMENT 'Technician assigned',
  slot_start TIMESTAMP NOT NULL COMMENT 'Window start',
  slot_end TIMESTAMP NOT NULL COMMENT 'Window end',
  appointment_status STRING NOT NULL COMMENT 'Appointment status (TMF646)',
  arrived_at TIMESTAMP COMMENT 'Technician arrived',
  CONSTRAINT appointment_pk PRIMARY KEY (appointment_id),
  CONSTRAINT appointment_work_order_id_fk FOREIGN KEY (work_order_id) REFERENCES operations.work_order (work_order_id),
  CONSTRAINT appointment_technician_id_fk FOREIGN KEY (technician_id) REFERENCES operations.technician (technician_id)
)
COMMENT 'Appointment slots booked for work orders (SID Appointment; TMF646).';

CREATE TABLE IF NOT EXISTS operations.lifecycle_observation (
  lifecycle_observation_id STRING NOT NULL COMMENT 'Delivery identifier',
  trouble_ticket_status_change_id STRING NOT NULL COMMENT 'Canonical source record',
  event_time TIMESTAMP NOT NULL COMMENT 'Original business event time',
  arrival_time TIMESTAMP NOT NULL COMMENT 'Time this delivery arrived',
  processed_time TIMESTAMP NOT NULL COMMENT 'Time this delivery was processed',
  delivery_sequence INT NOT NULL COMMENT 'Source delivery attempt',
  is_duplicate BOOLEAN NOT NULL COMMENT 'Repeated delivery of the same canonical source',
  source_record_key STRING NOT NULL COMMENT 'Stable source-system identity',
  CONSTRAINT lifecycle_observation_pk PRIMARY KEY (lifecycle_observation_id),
  CONSTRAINT lifecycle_observation_trouble_ticket_status_change_id_fk FOREIGN KEY (trouble_ticket_status_change_id) REFERENCES operations.trouble_ticket_status_history (trouble_ticket_status_change_id)
)
COMMENT 'Source deliveries retain canonical identity and independent arrival order.';

CREATE TABLE IF NOT EXISTS agentic.agent_decision (
  agent_decision_id STRING NOT NULL COMMENT 'Agent decision identifier',
  agent_task_id STRING NOT NULL COMMENT 'Assessment task',
  prediction_id STRING NOT NULL COMMENT 'Prediction from the same model inference',
  policy_decision_id STRING NOT NULL COMMENT 'Decision for the same authorization policy',
  decision_type STRING NOT NULL COMMENT 'Exact authorization result from the recorded policy decision',
  reason_summary STRING NOT NULL COMMENT 'Explanation linking evidence to the applicable policy',
  decided_at TIMESTAMP NOT NULL COMMENT 'Time the assessment decision was recorded',
  CONSTRAINT agent_decision_pk PRIMARY KEY (agent_decision_id),
  CONSTRAINT agent_decision_agent_task_id_fk FOREIGN KEY (agent_task_id) REFERENCES agentic.agent_task (agent_task_id),
  CONSTRAINT agent_decision_prediction_id_fk FOREIGN KEY (prediction_id) REFERENCES ai.prediction (prediction_id),
  CONSTRAINT agent_decision_policy_decision_id_fk FOREIGN KEY (policy_decision_id) REFERENCES policy.policy_decision (policy_decision_id)
)
COMMENT 'Explainable agent assessment linked to model prediction and policy authority.';

CREATE TABLE IF NOT EXISTS agentic.agent_handover (
  agent_handover_id STRING NOT NULL COMMENT 'Handover identifier',
  remediation_execution_id STRING NOT NULL COMMENT 'Failed action requiring review',
  agent_task_id STRING NOT NULL COMMENT 'Assessment task for the same recommendation',
  from_agent_id STRING NOT NULL COMMENT 'Remediation agent handing over',
  to_agent_id STRING NOT NULL COMMENT 'Distinct supervisory agent receiving the handover',
  handover_reason STRING NOT NULL COMMENT 'Reason for escalation',
  handover_state STRING NOT NULL COMMENT 'Supervisory receipt state',
  handed_over_at TIMESTAMP NOT NULL COMMENT 'Time the failure was escalated',
  CONSTRAINT agent_handover_pk PRIMARY KEY (agent_handover_id),
  CONSTRAINT agent_handover_remediation_execution_id_fk FOREIGN KEY (remediation_execution_id) REFERENCES automation.automation_action (remediation_execution_id),
  CONSTRAINT agent_handover_agent_task_id_fk FOREIGN KEY (agent_task_id) REFERENCES agentic.agent_task (agent_task_id),
  CONSTRAINT agent_handover_from_agent_id_fk FOREIGN KEY (from_agent_id) REFERENCES agentic.agent (agent_id),
  CONSTRAINT agent_handover_to_agent_id_fk FOREIGN KEY (to_agent_id) REFERENCES agentic.agent (agent_id)
)
COMMENT 'Failed simulated action escalated from its remediation agent to its supervisor.';

CREATE TABLE IF NOT EXISTS agentic.agent_interaction (
  agent_interaction_id STRING NOT NULL COMMENT 'Interaction identifier',
  agent_task_id STRING NOT NULL COMMENT 'Task producing the interaction',
  interaction_type STRING NOT NULL COMMENT 'Trace stage',
  tool_name STRING NOT NULL COMMENT 'Simulated evidence tool',
  interaction_state STRING NOT NULL COMMENT 'Recorded call state',
  content_summary STRING NOT NULL COMMENT 'Synthetic trace description',
  interacted_at TIMESTAMP NOT NULL COMMENT 'Trace event time',
  CONSTRAINT agent_interaction_pk PRIMARY KEY (agent_interaction_id),
  CONSTRAINT agent_interaction_agent_task_id_fk FOREIGN KEY (agent_task_id) REFERENCES agentic.agent_task (agent_task_id)
)
COMMENT 'Request and response trace retained for one agent assessment task.';

CREATE TABLE IF NOT EXISTS agentic.agent_memory (
  agent_memory_id STRING NOT NULL COMMENT 'Memory record identifier',
  agent_task_id STRING NOT NULL COMMENT 'Task retaining the context',
  knowledge_object_id STRING NOT NULL COMMENT 'Applicable policy runbook retrieved by the task',
  memory_type STRING NOT NULL COMMENT 'Kind of recorded context',
  memory_summary STRING NOT NULL COMMENT 'Short description of the retained evidence',
  recorded_at TIMESTAMP NOT NULL COMMENT 'Time the task context was recorded',
  CONSTRAINT agent_memory_pk PRIMARY KEY (agent_memory_id),
  CONSTRAINT agent_memory_agent_task_id_fk FOREIGN KEY (agent_task_id) REFERENCES agentic.agent_task (agent_task_id),
  CONSTRAINT agent_memory_knowledge_object_id_fk FOREIGN KEY (knowledge_object_id) REFERENCES knowledge.knowledge_object (knowledge_object_id)
)
COMMENT 'Runbook evidence retained in an agent task context.';

CREATE TABLE IF NOT EXISTS operations.field_visit (
  field_visit_id STRING NOT NULL COMMENT 'Attendance event identifier',
  appointment_id STRING NOT NULL COMMENT 'Appointment attended',
  work_order_id STRING NOT NULL COMMENT 'Field work performed',
  technician_id STRING COMMENT 'Attending technician, when recorded',
  customer_facing_service_id STRING COMMENT 'Service receiving field work',
  geographic_address_id STRING COMMENT 'Customer premises visited',
  cell_site_id STRING COMMENT 'Network location visited',
  visit_type STRING NOT NULL COMMENT 'Source work classification',
  visit_outcome STRING NOT NULL COMMENT 'Attendance outcome',
  arrived_at TIMESTAMP NOT NULL COMMENT 'Recorded actual arrival',
  departed_at TIMESTAMP COMMENT 'Scenario attendance end inferred from labor duration',
  labor_minutes INT NOT NULL COMMENT 'Scenario attendance duration for costing',
  dispatch_cost DECIMAL(12,2) NOT NULL COMMENT 'Dispatch cost in USD',
  labor_cost DECIMAL(12,2) NOT NULL COMMENT 'Labor cost in USD at the reference hourly rate',
  source_event_time TIMESTAMP NOT NULL COMMENT 'Attendance source event',
  ingested_at TIMESTAMP NOT NULL COMMENT 'Attendance arrival in operations',
  processed_at TIMESTAMP NOT NULL COMMENT 'Attendance processed',
  CONSTRAINT field_visit_pk PRIMARY KEY (field_visit_id),
  CONSTRAINT field_visit_appointment_id_fk FOREIGN KEY (appointment_id) REFERENCES operations.appointment (appointment_id),
  CONSTRAINT field_visit_work_order_id_fk FOREIGN KEY (work_order_id) REFERENCES operations.work_order (work_order_id),
  CONSTRAINT field_visit_technician_id_fk FOREIGN KEY (technician_id) REFERENCES operations.technician (technician_id),
  CONSTRAINT field_visit_customer_facing_service_id_fk FOREIGN KEY (customer_facing_service_id) REFERENCES service.customer_facing_service (customer_facing_service_id),
  CONSTRAINT field_visit_geographic_address_id_fk FOREIGN KEY (geographic_address_id) REFERENCES reference.geographic_address (geographic_address_id),
  CONSTRAINT field_visit_cell_site_id_fk FOREIGN KEY (cell_site_id) REFERENCES network.site (cell_site_id)
)
COMMENT 'Actual technician attendance linked to an appointment and work order. Unattended appointments are excluded.';

-- Allowed values and ranges
ALTER TABLE billing.bill_cycle ADD CONSTRAINT bill_cycle_cycle_day_chk CHECK (cycle_day BETWEEN 1 AND 28);
ALTER TABLE billing.bill_cycle ADD CONSTRAINT bill_cycle_frequency_chk CHECK (frequency IN ('monthly'));
ALTER TABLE billing.bill_cycle ADD CONSTRAINT bill_cycle_payment_due_days_chk CHECK (payment_due_days BETWEEN 1 AND 60);
ALTER TABLE commercial.market_segment ADD CONSTRAINT market_segment_segment_type_chk CHECK (segment_type IN ('consumer', 'small_business', 'enterprise', 'government', 'wholesale'));
ALTER TABLE commercial.party ADD CONSTRAINT party_party_type_chk CHECK (party_type IN ('individual', 'organization'));
ALTER TABLE commercial.party ADD CONSTRAINT party_party_status_chk CHECK (party_status IN ('initialized', 'validated', 'closed', 'deceased'));
ALTER TABLE commercial.product_specification ADD CONSTRAINT product_specification_product_line_chk CHECK (product_line IN ('mobility', 'home_internet', 'voice', 'business_connectivity', 'device', 'add_on'));
ALTER TABLE commercial.product_specification ADD CONSTRAINT product_specification_product_family_chk CHECK (product_family IN ('mobile', 'fiber_broadband', 'dsl_broadband', 'fixed_wireless', 'voip', 'dedicated_internet', 'ethernet', 'device', 'add_on'));
ALTER TABLE commercial.product_specification ADD CONSTRAINT product_specification_brand_chk CHECK (brand IN ('main', 'prepaid_brand', 'business'));
ALTER TABLE commercial.product_specification ADD CONSTRAINT product_specification_lifecycle_status_chk CHECK (lifecycle_status IN ('in_study', 'in_design', 'in_test', 'active', 'launched', 'retired', 'obsolete', 'rejected'));
ALTER TABLE network.resource_specification ADD CONSTRAINT resource_specification_resource_category_chk CHECK (resource_category IN ('logical', 'physical'));
ALTER TABLE network.resource_specification ADD CONSTRAINT resource_specification_resource_type_chk CHECK (resource_type IN ('phone_number', 'sim', 'esim_profile', 'handset', 'tablet', 'wearable', 'hotspot', 'ont', 'router', 'fwa_gateway', 'voip_adapter', 'cell_site', 'radio_cell', 'olt', 'dslam', 'iot_module', 'ethernet_aggregation'));
ALTER TABLE network.resource_specification ADD CONSTRAINT resource_specification_technology_chk CHECK (technology IN ('lte', 'nr', 'gpon', 'xgs_pon', 'vdsl2', 'ethernet', 'none'));
ALTER TABLE network.resource_specification ADD CONSTRAINT resource_specification_lifecycle_status_chk CHECK (lifecycle_status IN ('active', 'end_of_sale', 'retired'));
ALTER TABLE reference.calendar_date ADD CONSTRAINT calendar_date_year_chk CHECK (year BETWEEN 1990 AND 2100);
ALTER TABLE reference.calendar_date ADD CONSTRAINT calendar_date_quarter_chk CHECK (quarter BETWEEN 1 AND 4);
ALTER TABLE reference.calendar_date ADD CONSTRAINT calendar_date_month_chk CHECK (month BETWEEN 1 AND 12);
ALTER TABLE reference.geographic_area ADD CONSTRAINT geographic_area_area_type_chk CHECK (area_type IN ('country', 'state', 'market', 'county', 'rate_center'));
ALTER TABLE service.service_specification ADD CONSTRAINT service_specification_specification_type_chk CHECK (specification_type IN ('customer_facing', 'resource_facing'));
ALTER TABLE service.service_specification ADD CONSTRAINT service_specification_service_type_chk CHECK (service_type IN ('mobile_voice', 'mobile_data', 'messaging', 'fiber_broadband', 'fixed_wireless', 'dsl_broadband', 'voip', 'dedicated_internet', 'ethernet'));
ALTER TABLE service.service_specification ADD CONSTRAINT service_specification_lifecycle_status_chk CHECK (lifecycle_status IN ('in_design', 'active', 'retired'));
ALTER TABLE analytics.care_daily_kpi ADD CONSTRAINT care_daily_kpi_channel_chk CHECK (channel IN ('call_center', 'chat', 'app', 'store', 'social', 'email', 'ivr'));
ALTER TABLE analytics.care_daily_kpi ADD CONSTRAINT care_daily_kpi_interactions_chk CHECK (interactions BETWEEN 0 AND 10000000);
ALTER TABLE analytics.care_daily_kpi ADD CONSTRAINT care_daily_kpi_first_contact_resolution_rate_chk CHECK (first_contact_resolution_rate BETWEEN 0 AND 1);
ALTER TABLE analytics.care_daily_kpi ADD CONSTRAINT care_daily_kpi_avg_handle_seconds_chk CHECK (avg_handle_seconds BETWEEN 0 AND 100000);
ALTER TABLE analytics.care_daily_kpi ADD CONSTRAINT care_daily_kpi_tickets_opened_chk CHECK (tickets_opened BETWEEN 0 AND 10000000);
ALTER TABLE analytics.network_daily_kpi ADD CONSTRAINT network_daily_kpi_technology_chk CHECK (technology IN ('lte', 'nr', 'fiber', 'fixed_wireless', 'dsl'));
ALTER TABLE analytics.network_daily_kpi ADD CONSTRAINT network_daily_kpi_availability_pct_chk CHECK (availability_pct BETWEEN 0 AND 100);
ALTER TABLE analytics.network_daily_kpi ADD CONSTRAINT network_daily_kpi_dropped_call_rate_chk CHECK (dropped_call_rate BETWEEN 0 AND 1);
ALTER TABLE analytics.network_daily_kpi ADD CONSTRAINT network_daily_kpi_avg_download_mbps_chk CHECK (avg_download_mbps BETWEEN 0 AND 100000);
ALTER TABLE analytics.network_daily_kpi ADD CONSTRAINT network_daily_kpi_incidents_chk CHECK (incidents BETWEEN 0 AND 100000);
ALTER TABLE analytics.revenue_month_summary ADD CONSTRAINT revenue_month_summary_product_line_chk CHECK (product_line IN ('mobility', 'home_internet', 'voice', 'business_connectivity', 'device', 'add_on'));
ALTER TABLE analytics.revenue_month_summary ADD CONSTRAINT revenue_month_summary_billed_revenue_chk CHECK (billed_revenue BETWEEN -1000000 AND 10000000000);
ALTER TABLE analytics.revenue_month_summary ADD CONSTRAINT revenue_month_summary_active_services_chk CHECK (active_services BETWEEN 0 AND 1000000000);
ALTER TABLE analytics.revenue_month_summary ADD CONSTRAINT revenue_month_summary_arpu_chk CHECK (arpu BETWEEN -1000 AND 100000);
ALTER TABLE commercial.campaign ADD CONSTRAINT campaign_campaign_type_chk CHECK (campaign_type IN ('acquisition', 'retention', 'upsell', 'win_back', 'awareness'));
ALTER TABLE commercial.campaign ADD CONSTRAINT campaign_campaign_channel_chk CHECK (campaign_channel IN ('email', 'sms', 'direct_mail', 'digital', 'tv', 'retail'));
ALTER TABLE commercial.campaign ADD CONSTRAINT campaign_budget_amount_chk CHECK (budget_amount BETWEEN 0 AND 1000000000);
ALTER TABLE commercial.individual ADD CONSTRAINT individual_preferred_language_chk CHECK (preferred_language IN ('en', 'es', 'other'));
ALTER TABLE commercial.organization ADD CONSTRAINT organization_organization_type_chk CHECK (organization_type IN ('company', 'government', 'non_profit', 'sole_proprietor'));
ALTER TABLE commercial.organization ADD CONSTRAINT organization_employee_count_chk CHECK (employee_count BETWEEN 1 AND 1000000);
ALTER TABLE commercial.partner ADD CONSTRAINT partner_partner_type_chk CHECK (partner_type IN ('device_manufacturer', 'network_vendor', 'roaming_operator', 'interconnect_carrier', 'authorized_dealer', 'mvno', 'field_contractor'));
ALTER TABLE commercial.partner ADD CONSTRAINT partner_partner_status_chk CHECK (partner_status IN ('active', 'suspended', 'terminated'));
ALTER TABLE commercial.party_consent ADD CONSTRAINT party_consent_consent_type_chk CHECK (consent_type IN ('marketing_email', 'marketing_sms', 'cpni_sharing', 'data_analytics', 'third_party_sharing'));
ALTER TABLE commercial.party_consent ADD CONSTRAINT party_consent_consent_status_chk CHECK (consent_status IN ('granted', 'withdrawn'));
ALTER TABLE commercial.party_consent ADD CONSTRAINT party_consent_capture_channel_chk CHECK (capture_channel IN ('online', 'app', 'store', 'phone'));
ALTER TABLE commercial.party_identification ADD CONSTRAINT party_identification_identification_type_chk CHECK (identification_type IN ('drivers_license', 'passport', 'state_id', 'business_registration', 'tax_id'));
ALTER TABLE commercial.party_role ADD CONSTRAINT party_role_role_type_chk CHECK (role_type IN ('customer', 'billing_contact', 'technical_contact', 'authorized_user', 'partner_contact', 'employee'));
ALTER TABLE commercial.product_offering ADD CONSTRAINT product_offering_offering_type_chk CHECK (offering_type IN ('plan', 'device', 'add_on', 'bundle'));
ALTER TABLE commercial.product_offering ADD CONSTRAINT product_offering_payment_type_chk CHECK (payment_type IN ('postpaid', 'prepaid', 'one_time'));
ALTER TABLE commercial.product_offering ADD CONSTRAINT product_offering_lifecycle_status_chk CHECK (lifecycle_status IN ('in_study', 'in_design', 'in_test', 'active', 'launched', 'retired', 'obsolete', 'rejected'));
ALTER TABLE commercial.product_spec_characteristic ADD CONSTRAINT product_spec_characteristic_value_type_chk CHECK (value_type IN ('string', 'number', 'boolean', 'date'));
ALTER TABLE network.resource_spec_characteristic ADD CONSTRAINT resource_spec_characteristic_value_type_chk CHECK (value_type IN ('string', 'number', 'boolean', 'date'));
ALTER TABLE network.site ADD CONSTRAINT site_latitude_chk CHECK (latitude BETWEEN -90 AND 90);
ALTER TABLE network.site ADD CONSTRAINT site_longitude_chk CHECK (longitude BETWEEN -180 AND 180);
ALTER TABLE network.site ADD CONSTRAINT site_site_type_chk CHECK (site_type IN ('macro', 'small_cell', 'indoor_das'));
ALTER TABLE network.site ADD CONSTRAINT site_structure_ownership_chk CHECK (structure_ownership IN ('owned', 'leased_tower', 'rooftop_lease'));
ALTER TABLE network.site ADD CONSTRAINT site_site_status_chk CHECK (site_status IN ('planned', 'in_service', 'decommissioned'));
ALTER TABLE operations.credit_risk_profile ADD CONSTRAINT credit_risk_profile_credit_score_chk CHECK (credit_score BETWEEN 300 AND 850);
ALTER TABLE operations.credit_risk_profile ADD CONSTRAINT credit_risk_profile_credit_risk_rating_chk CHECK (credit_risk_rating IN ('low', 'medium', 'high'));
ALTER TABLE operations.credit_risk_profile ADD CONSTRAINT credit_risk_profile_deposit_required_amount_chk CHECK (deposit_required_amount BETWEEN 0 AND 100000);
ALTER TABLE operations.incident ADD CONSTRAINT incident_incident_type_chk CHECK (incident_type IN ('outage', 'degradation', 'planned_maintenance'));
ALTER TABLE operations.incident ADD CONSTRAINT incident_root_cause_category_chk CHECK (root_cause_category IN ('power', 'fiber_cut', 'equipment', 'software', 'weather', 'third_party'));
ALTER TABLE operations.incident ADD CONSTRAINT incident_severity_chk CHECK (severity IN ('sev1', 'sev2', 'sev3', 'sev4'));
ALTER TABLE operations.incident ADD CONSTRAINT incident_customers_affected_chk CHECK (customers_affected BETWEEN 0 AND 100000000);
ALTER TABLE reference.geographic_address ADD CONSTRAINT geographic_address_country_code_chk CHECK (country_code IN ('US'));
ALTER TABLE reference.geographic_address ADD CONSTRAINT geographic_address_latitude_chk CHECK (latitude BETWEEN -90 AND 90);
ALTER TABLE reference.geographic_address ADD CONSTRAINT geographic_address_longitude_chk CHECK (longitude BETWEEN -180 AND 180);
ALTER TABLE reference.tax_jurisdiction ADD CONSTRAINT tax_jurisdiction_jurisdiction_level_chk CHECK (jurisdiction_level IN ('federal', 'state', 'county', 'city', 'special_district'));
ALTER TABLE service.service_spec_characteristic ADD CONSTRAINT service_spec_characteristic_value_type_chk CHECK (value_type IN ('string', 'number', 'boolean', 'date'));
ALTER TABLE charging.usage_tariff ADD CONSTRAINT usage_tariff_usage_kind_chk CHECK (usage_kind IN ('data', 'voice', 'sms', 'roaming_data', 'roaming_voice', 'broadband'));
ALTER TABLE charging.usage_tariff ADD CONSTRAINT usage_tariff_unit_of_measure_chk CHECK (unit_of_measure IN ('gb', 'minute', 'message'));
ALTER TABLE charging.usage_tariff ADD CONSTRAINT usage_tariff_monthly_allowance_chk CHECK (monthly_allowance BETWEEN 0 AND 1000000);
ALTER TABLE charging.usage_tariff ADD CONSTRAINT usage_tariff_unit_rate_chk CHECK (unit_rate BETWEEN 0 AND 100000);
ALTER TABLE charging.usage_tariff ADD CONSTRAINT usage_tariff_sold_download_mbps_chk CHECK (sold_download_mbps BETWEEN 0 AND 10000);
ALTER TABLE charging.usage_tariff ADD CONSTRAINT usage_tariff_currency_code_chk CHECK (currency_code IN ('USD'));
ALTER TABLE commercial.bundled_product_offering ADD CONSTRAINT bundled_product_offering_min_quantity_chk CHECK (min_quantity BETWEEN 0 AND 100);
ALTER TABLE commercial.bundled_product_offering ADD CONSTRAINT bundled_product_offering_max_quantity_chk CHECK (max_quantity BETWEEN 1 AND 100);
ALTER TABLE commercial.contact_medium ADD CONSTRAINT contact_medium_medium_type_chk CHECK (medium_type IN ('email', 'mobile_phone', 'landline', 'postal_address'));
ALTER TABLE commercial.customer ADD CONSTRAINT customer_customer_segment_chk CHECK (customer_segment IN ('consumer', 'small_business', 'enterprise', 'government', 'wholesale'));
ALTER TABLE commercial.customer ADD CONSTRAINT customer_customer_status_chk CHECK (customer_status IN ('prospect', 'active', 'suspended', 'closed'));
ALTER TABLE commercial.equipment_purchase_order ADD CONSTRAINT equipment_purchase_order_quantity_chk CHECK (quantity BETWEEN 1 AND 10000000);
ALTER TABLE commercial.equipment_purchase_order ADD CONSTRAINT equipment_purchase_order_unit_cost_chk CHECK (unit_cost BETWEEN 0 AND 10000000);
ALTER TABLE commercial.equipment_purchase_order ADD CONSTRAINT equipment_purchase_order_order_status_chk CHECK (order_status IN ('open', 'partially_received', 'received', 'cancelled'));
ALTER TABLE commercial.product_offering_price ADD CONSTRAINT product_offering_price_price_type_chk CHECK (price_type IN ('recurring', 'one_time', 'usage', 'installment'));
ALTER TABLE commercial.product_offering_price ADD CONSTRAINT product_offering_price_recurring_period_chk CHECK (recurring_period IN ('month', 'year'));
ALTER TABLE commercial.product_offering_price ADD CONSTRAINT product_offering_price_unit_of_measure_chk CHECK (unit_of_measure IN ('gb', 'minute', 'message', 'line'));
ALTER TABLE commercial.product_offering_price ADD CONSTRAINT product_offering_price_amount_chk CHECK (amount BETWEEN 0 AND 100000);
ALTER TABLE commercial.product_offering_price ADD CONSTRAINT product_offering_price_currency_code_chk CHECK (currency_code IN ('USD'));
ALTER TABLE commercial.promotion ADD CONSTRAINT promotion_promotion_type_chk CHECK (promotion_type IN ('discount', 'device_credit', 'trade_in', 'bundle_discount', 'free_months'));
ALTER TABLE commercial.promotion ADD CONSTRAINT promotion_discount_amount_chk CHECK (discount_amount BETWEEN 0 AND 10000);
ALTER TABLE commercial.promotion ADD CONSTRAINT promotion_discount_pct_chk CHECK (discount_pct BETWEEN 0 AND 100);
ALTER TABLE commercial.promotion ADD CONSTRAINT promotion_duration_months_chk CHECK (duration_months BETWEEN 0 AND 60);
ALTER TABLE commercial.sales_channel ADD CONSTRAINT sales_channel_channel_type_chk CHECK (channel_type IN ('company_store', 'authorized_dealer', 'national_retail', 'online', 'telesales', 'business_sales'));
ALTER TABLE commercial.settlement_account ADD CONSTRAINT settlement_account_settlement_currency_chk CHECK (settlement_currency IN ('USD', 'EUR', 'SDR'));
ALTER TABLE commercial.settlement_account ADD CONSTRAINT settlement_account_payment_terms_days_chk CHECK (payment_terms_days BETWEEN 0 AND 180);
ALTER TABLE commercial.settlement_account ADD CONSTRAINT settlement_account_account_status_chk CHECK (account_status IN ('active', 'suspended', 'closed'));
ALTER TABLE network.building ADD CONSTRAINT building_building_type_chk CHECK (building_type IN ('equipment_shelter', 'street_cabinet', 'commercial_building'));
ALTER TABLE network.building ADD CONSTRAINT building_floor_count_chk CHECK (floor_count BETWEEN 1 AND 30);
ALTER TABLE network.carrier ADD CONSTRAINT carrier_technology_chk CHECK (technology IN ('lte', 'nr'));
ALTER TABLE network.carrier ADD CONSTRAINT carrier_frequency_band_chk CHECK (frequency_band IN ('low_band', 'mid_band', 'mmwave'));
ALTER TABLE network.carrier ADD CONSTRAINT carrier_center_frequency_mhz_chk CHECK (center_frequency_mhz BETWEEN 600 AND 40000);
ALTER TABLE network.carrier ADD CONSTRAINT carrier_bandwidth_mhz_chk CHECK (bandwidth_mhz BETWEEN 5 AND 400);
ALTER TABLE network.cluster ADD CONSTRAINT cluster_cluster_type_chk CHECK (cluster_type IN ('edge_cloud'));
ALTER TABLE network.cluster ADD CONSTRAINT cluster_orchestrator_chk CHECK (orchestrator IN ('kubernetes'));
ALTER TABLE network.customer_premises_equipment ADD CONSTRAINT customer_premises_equipment_equipment_type_chk CHECK (equipment_type IN ('ont', 'router', 'fwa_gateway', 'voip_adapter'));
ALTER TABLE network.customer_premises_equipment ADD CONSTRAINT customer_premises_equipment_equipment_status_chk CHECK (equipment_status IN ('in_warehouse', 'shipped', 'installed', 'returned', 'faulty'));
ALTER TABLE network.radio_cell ADD CONSTRAINT radio_cell_technology_chk CHECK (technology IN ('lte', 'nr'));
ALTER TABLE network.radio_cell ADD CONSTRAINT radio_cell_frequency_band_chk CHECK (frequency_band IN ('low_band', 'mid_band', 'mmwave'));
ALTER TABLE network.radio_cell ADD CONSTRAINT radio_cell_sector_chk CHECK (sector BETWEEN 1 AND 6);
ALTER TABLE network.radio_cell ADD CONSTRAINT radio_cell_max_capacity_mbps_chk CHECK (max_capacity_mbps BETWEEN 1 AND 100000);
ALTER TABLE network.radio_cell ADD CONSTRAINT radio_cell_administrative_state_chk CHECK (administrative_state IN ('locked', 'unlocked', 'shutdown'));
ALTER TABLE network.radio_cell ADD CONSTRAINT radio_cell_operational_state_chk CHECK (operational_state IN ('enable', 'disable'));
ALTER TABLE network.sector ADD CONSTRAINT sector_sector_number_chk CHECK (sector_number BETWEEN 1 AND 6);
ALTER TABLE network.sector ADD CONSTRAINT sector_azimuth_degrees_chk CHECK (azimuth_degrees BETWEEN 0 AND 359);
ALTER TABLE network.sector ADD CONSTRAINT sector_electrical_tilt_degrees_chk CHECK (electrical_tilt_degrees BETWEEN 0 AND 15);
ALTER TABLE operations.major_incident ADD CONSTRAINT major_incident_major_incident_status_chk CHECK (major_incident_status IN ('in_progress', 'resolved'));
ALTER TABLE operations.major_incident ADD CONSTRAINT major_incident_customers_affected_chk CHECK (customers_affected BETWEEN 0 AND 100000000);
ALTER TABLE operations.major_incident ADD CONSTRAINT major_incident_communications_priority_chk CHECK (communications_priority IN ('urgent', 'high'));
ALTER TABLE operations.root_cause ADD CONSTRAINT root_cause_root_cause_category_chk CHECK (root_cause_category IN ('power', 'fiber_cut', 'equipment', 'software', 'weather', 'third_party'));
ALTER TABLE operations.root_cause ADD CONSTRAINT root_cause_assessment_status_chk CHECK (assessment_status IN ('suspected', 'confirmed'));
ALTER TABLE operations.technician ADD CONSTRAINT technician_employment_type_chk CHECK (employment_type IN ('employee', 'contractor'));
ALTER TABLE operations.technician ADD CONSTRAINT technician_primary_skill_chk CHECK (primary_skill IN ('fiber_install', 'copper', 'wireless_site', 'business_ethernet', 'cpe'));
ALTER TABLE operations.technician ADD CONSTRAINT technician_technician_status_chk CHECK (technician_status IN ('active', 'inactive'));
ALTER TABLE reference.geographic_site ADD CONSTRAINT geographic_site_site_type_chk CHECK (site_type IN ('single_family', 'multi_dwelling_unit', 'business_premises'));
ALTER TABLE reference.geographic_site ADD CONSTRAINT geographic_site_living_units_chk CHECK (living_units BETWEEN 1 AND 10000);
ALTER TABLE reference.geographic_site ADD CONSTRAINT geographic_site_serviceability_status_chk CHECK (serviceability_status IN ('not_passed', 'passed_not_serviceable', 'serviceable', 'connected'));
ALTER TABLE service.service_qualification ADD CONSTRAINT service_qualification_qualification_result_chk CHECK (qualification_result IN ('qualified', 'alternate', 'unqualified'));
ALTER TABLE service.service_qualification ADD CONSTRAINT service_qualification_max_download_mbps_chk CHECK (max_download_mbps BETWEEN 0 AND 10000);
ALTER TABLE analytics.customer_month_summary ADD CONSTRAINT customer_month_summary_mobile_lines_chk CHECK (mobile_lines BETWEEN 0 AND 100000);
ALTER TABLE analytics.customer_month_summary ADD CONSTRAINT customer_month_summary_fixed_services_chk CHECK (fixed_services BETWEEN 0 AND 100000);
ALTER TABLE analytics.customer_month_summary ADD CONSTRAINT customer_month_summary_billed_amount_chk CHECK (billed_amount BETWEEN -100000 AND 100000000);
ALTER TABLE analytics.customer_month_summary ADD CONSTRAINT customer_month_summary_paid_amount_chk CHECK (paid_amount BETWEEN 0 AND 100000000);
ALTER TABLE analytics.customer_month_summary ADD CONSTRAINT customer_month_summary_interactions_chk CHECK (interactions BETWEEN 0 AND 10000);
ALTER TABLE analytics.customer_month_summary ADD CONSTRAINT customer_month_summary_latest_nps_chk CHECK (latest_nps BETWEEN 0 AND 10);
ALTER TABLE commercial.agreement ADD CONSTRAINT agreement_agreement_type_chk CHECK (agreement_type IN ('consumer_terms', 'business_master_agreement', 'government_contract'));
ALTER TABLE commercial.agreement ADD CONSTRAINT agreement_agreement_status_chk CHECK (agreement_status IN ('draft', 'active', 'expired', 'terminated'));
ALTER TABLE commercial.agreement ADD CONSTRAINT agreement_term_months_chk CHECK (term_months BETWEEN 0 AND 120);
ALTER TABLE commercial.customer_account ADD CONSTRAINT customer_account_account_type_chk CHECK (account_type IN ('consumer', 'business', 'government'));
ALTER TABLE commercial.customer_account ADD CONSTRAINT customer_account_account_status_chk CHECK (account_status IN ('active', 'suspended', 'closed'));
ALTER TABLE commercial.lead ADD CONSTRAINT lead_lead_type_chk CHECK (lead_type IN ('new_business', 'cross_sell'));
ALTER TABLE commercial.lead ADD CONSTRAINT lead_lead_status_chk CHECK (lead_status IN ('open', 'qualified', 'converted', 'disqualified'));
ALTER TABLE commercial.lead ADD CONSTRAINT lead_source_system_chk CHECK (source_system IN ('crm'));
ALTER TABLE commercial.partner_agreement ADD CONSTRAINT partner_agreement_agreement_type_chk CHECK (agreement_type IN ('roaming', 'interconnect', 'dealer_commission', 'supply', 'wholesale_mvno', 'field_services'));
ALTER TABLE commercial.partner_agreement ADD CONSTRAINT partner_agreement_settlement_currency_chk CHECK (settlement_currency IN ('USD', 'EUR', 'SDR'));
ALTER TABLE commercial.quote ADD CONSTRAINT quote_quote_status_chk CHECK (quote_status IN ('in_progress', 'pending', 'approved', 'cancelled', 'accepted', 'rejected', 'expired'));
ALTER TABLE commercial.quote ADD CONSTRAINT quote_total_monthly_amount_chk CHECK (total_monthly_amount BETWEEN 0 AND 100000000);
ALTER TABLE commercial.quote ADD CONSTRAINT quote_total_one_time_amount_chk CHECK (total_one_time_amount BETWEEN 0 AND 100000000);
ALTER TABLE commercial.quote ADD CONSTRAINT quote_proposed_quantity_chk CHECK (proposed_quantity BETWEEN 1 AND 1000000);
ALTER TABLE commercial.quote ADD CONSTRAINT quote_proposed_quantity_unit_chk CHECK (proposed_quantity_unit IN ('line', 'site', 'circuit'));
ALTER TABLE commercial.quote ADD CONSTRAINT quote_proposed_unit_monthly_amount_chk CHECK (proposed_unit_monthly_amount BETWEEN 0 AND 100000000);
ALTER TABLE commercial.quote ADD CONSTRAINT quote_proposed_unit_one_time_amount_chk CHECK (proposed_unit_one_time_amount BETWEEN 0 AND 100000000);
ALTER TABLE network.radio_cell_performance_daily ADD CONSTRAINT radio_cell_performance_daily_traffic_gb_chk CHECK (traffic_gb BETWEEN 0 AND 10000000);
ALTER TABLE network.radio_cell_performance_daily ADD CONSTRAINT radio_cell_performance_daily_voice_minutes_chk CHECK (voice_minutes BETWEEN 0 AND 100000000);
ALTER TABLE network.radio_cell_performance_daily ADD CONSTRAINT radio_cell_performance_daily_peak_prb_utilization_pct_chk CHECK (peak_prb_utilization_pct BETWEEN 0 AND 100);
ALTER TABLE network.radio_cell_performance_daily ADD CONSTRAINT radio_cell_performance_daily_availability_pct_chk CHECK (availability_pct BETWEEN 0 AND 100);
ALTER TABLE network.radio_cell_performance_daily ADD CONSTRAINT radio_cell_performance_daily_dropped_call_rate_chk CHECK (dropped_call_rate BETWEEN 0 AND 1);
ALTER TABLE network.radio_cell_performance_daily ADD CONSTRAINT radio_cell_performance_daily_avg_user_throughput_mbps_chk CHECK (avg_user_throughput_mbps BETWEEN 0 AND 100000);
ALTER TABLE network.room ADD CONSTRAINT room_room_type_chk CHECK (room_type IN ('equipment_room'));
ALTER TABLE network.room ADD CONSTRAINT room_floor_number_chk CHECK (floor_number BETWEEN 0 AND 29);
ALTER TABLE network.room ADD CONSTRAINT room_cooling_capacity_kw_chk CHECK (cooling_capacity_kw BETWEEN 1 AND 1000);
ALTER TABLE operations.problem ADD CONSTRAINT problem_problem_status_chk CHECK (problem_status IN ('investigating', 'known_error', 'resolved'));
ALTER TABLE commercial.account_relationship ADD CONSTRAINT account_relationship_relationship_type_chk CHECK (relationship_type IN ('parent_child', 'bill_to', 'pays_for'));
ALTER TABLE commercial.agreement_item ADD CONSTRAINT agreement_item_committed_quantity_chk CHECK (committed_quantity BETWEEN 0 AND 1000000);
ALTER TABLE commercial.agreement_item ADD CONSTRAINT agreement_item_committed_monthly_amount_chk CHECK (committed_monthly_amount BETWEEN 0 AND 100000000);
ALTER TABLE commercial.agreement_item ADD CONSTRAINT agreement_item_discount_pct_chk CHECK (discount_pct BETWEEN 0 AND 100);
ALTER TABLE commercial.billing_account ADD CONSTRAINT billing_account_payment_method_chk CHECK (payment_method IN ('autopay_card', 'autopay_bank', 'card', 'bank_transfer', 'check', 'cash_retail'));
ALTER TABLE commercial.billing_account ADD CONSTRAINT billing_account_bill_delivery_method_chk CHECK (bill_delivery_method IN ('paper', 'electronic'));
ALTER TABLE commercial.billing_account ADD CONSTRAINT billing_account_credit_limit_chk CHECK (credit_limit BETWEEN 0 AND 1000000);
ALTER TABLE commercial.billing_account ADD CONSTRAINT billing_account_currency_code_chk CHECK (currency_code IN ('USD'));
ALTER TABLE commercial.billing_account ADD CONSTRAINT billing_account_account_status_chk CHECK (account_status IN ('active', 'suspended', 'in_collections', 'closed'));
ALTER TABLE commercial.billing_account ADD CONSTRAINT billing_account_available_credit_balance_chk CHECK (available_credit_balance BETWEEN 0 AND 10000000);
ALTER TABLE commercial.customer_account_status_history ADD CONSTRAINT customer_account_status_history_previous_status_chk CHECK (previous_status IN ('active', 'suspended', 'closed'));
ALTER TABLE commercial.customer_account_status_history ADD CONSTRAINT customer_account_status_history_new_status_chk CHECK (new_status IN ('active', 'suspended', 'closed'));
ALTER TABLE commercial.customer_account_status_history ADD CONSTRAINT customer_account_status_history_reason_code_chk CHECK (reason_code IN ('new_account', 'non_payment', 'voluntary_cancel', 'port_out', 'fraud', 'reactivation', 'other'));
ALTER TABLE commercial.partner_settlement ADD CONSTRAINT partner_settlement_direction_chk CHECK (direction IN ('payable', 'receivable'));
ALTER TABLE commercial.partner_settlement ADD CONSTRAINT partner_settlement_amount_chk CHECK (amount BETWEEN 0 AND 1000000000);
ALTER TABLE commercial.partner_settlement ADD CONSTRAINT partner_settlement_settlement_status_chk CHECK (settlement_status IN ('calculated', 'invoiced', 'disputed', 'paid'));
ALTER TABLE network.rack ADD CONSTRAINT rack_rack_units_chk CHECK (rack_units BETWEEN 12 AND 52);
ALTER TABLE network.rack ADD CONSTRAINT rack_power_capacity_kw_chk CHECK (power_capacity_kw BETWEEN 1 AND 40);
ALTER TABLE billing.collection_case ADD CONSTRAINT collection_case_overdue_amount_chk CHECK (overdue_amount BETWEEN 0 AND 10000000);
ALTER TABLE billing.collection_case ADD CONSTRAINT collection_case_collection_stage_chk CHECK (collection_stage IN ('reminder', 'soft_suspend', 'hard_suspend', 'agency', 'written_off', 'resolved'));
ALTER TABLE billing.collection_case ADD CONSTRAINT collection_case_case_outcome_chk CHECK (case_outcome IN ('paid', 'payment_arrangement', 'written_off', 'open'));
ALTER TABLE billing.collection_case ADD CONSTRAINT collection_case_closure_method_chk CHECK (closure_method IN ('cash', 'credit', 'mixed'));
ALTER TABLE billing.customer_bill ADD CONSTRAINT customer_bill_amount_due_chk CHECK (amount_due BETWEEN -100000 AND 10000000);
ALTER TABLE billing.customer_bill ADD CONSTRAINT customer_bill_tax_amount_chk CHECK (tax_amount BETWEEN 0 AND 1000000);
ALTER TABLE billing.customer_bill ADD CONSTRAINT customer_bill_previous_balance_chk CHECK (previous_balance BETWEEN -100000 AND 10000000);
ALTER TABLE billing.customer_bill ADD CONSTRAINT customer_bill_bill_status_chk CHECK (bill_status IN ('new', 'on_hold', 'validated', 'sent', 'partially_paid', 'settled'));
ALTER TABLE billing.customer_bill ADD CONSTRAINT customer_bill_currency_code_chk CHECK (currency_code IN ('USD'));
ALTER TABLE billing.customer_bill ADD CONSTRAINT customer_bill_applied_credit_amount_chk CHECK (applied_credit_amount BETWEEN 0 AND 10000000);
ALTER TABLE billing.customer_bill ADD CONSTRAINT customer_bill_allocated_cash_amount_chk CHECK (allocated_cash_amount BETWEEN 0 AND 10000000);
ALTER TABLE billing.customer_bill ADD CONSTRAINT customer_bill_outstanding_amount_chk CHECK (outstanding_amount BETWEEN 0 AND 10000000);
ALTER TABLE billing.payment ADD CONSTRAINT payment_payment_method_chk CHECK (payment_method IN ('autopay_card', 'autopay_bank', 'card', 'bank_transfer', 'check', 'cash_retail', 'digital_wallet'));
ALTER TABLE billing.payment ADD CONSTRAINT payment_payment_channel_chk CHECK (payment_channel IN ('autopay', 'online', 'app', 'store', 'phone', 'mail'));
ALTER TABLE billing.payment ADD CONSTRAINT payment_amount_chk CHECK (amount BETWEEN 0 AND 10000000);
ALTER TABLE billing.payment ADD CONSTRAINT payment_payment_status_chk CHECK (payment_status IN ('pending', 'succeeded', 'failed', 'reversed'));
ALTER TABLE commercial.product ADD CONSTRAINT product_product_status_chk CHECK (product_status IN ('created', 'pending_active', 'active', 'suspended', 'pending_terminate', 'terminated', 'cancelled', 'aborted'));
ALTER TABLE commercial.product ADD CONSTRAINT product_termination_reason_chk CHECK (termination_reason IN ('voluntary', 'non_payment', 'port_out', 'upgrade', 'migration', 'fraud'));
ALTER TABLE commercial.product_order ADD CONSTRAINT product_order_order_status_chk CHECK (order_status IN ('acknowledged', 'rejected', 'pending', 'held', 'in_progress', 'cancelled', 'completed', 'failed', 'partial', 'assessing_cancellation', 'pending_cancellation'));
ALTER TABLE network.equipment ADD CONSTRAINT equipment_equipment_type_chk CHECK (equipment_type IN ('multiservice_chassis', 'radio_baseband', 'router', 'switch', 'server'));
ALTER TABLE network.equipment ADD CONSTRAINT equipment_vendor_chk CHECK (vendor IN ('northstar_networks', 'meridian_telecom', 'atlas_systems'));
ALTER TABLE network.equipment ADD CONSTRAINT equipment_power_draw_watts_chk CHECK (power_draw_watts BETWEEN 20 AND 5000);
ALTER TABLE network.equipment ADD CONSTRAINT equipment_administrative_state_chk CHECK (administrative_state IN ('unlocked', 'locked'));
ALTER TABLE billing.payment_allocation ADD CONSTRAINT payment_allocation_allocated_amount_chk CHECK (allocated_amount BETWEEN 0 AND 10000000);
ALTER TABLE charging.balance ADD CONSTRAINT balance_balance_type_chk CHECK (balance_type IN ('monetary', 'data', 'voice', 'messaging'));
ALTER TABLE charging.balance ADD CONSTRAINT balance_remaining_amount_chk CHECK (remaining_amount BETWEEN 0 AND 10000000);
ALTER TABLE charging.balance ADD CONSTRAINT balance_unit_of_measure_chk CHECK (unit_of_measure IN ('usd', 'gb', 'minute', 'message'));
ALTER TABLE charging.balance ADD CONSTRAINT balance_balance_status_chk CHECK (balance_status IN ('active', 'suspended', 'expired'));
ALTER TABLE commercial.campaign_response ADD CONSTRAINT campaign_response_response_type_chk CHECK (response_type IN ('sent', 'opened', 'clicked', 'offer_accepted', 'offer_declined', 'converted'));
ALTER TABLE commercial.opportunity ADD CONSTRAINT opportunity_opportunity_stage_chk CHECK (opportunity_stage IN ('discovery', 'proposal', 'negotiation', 'won', 'lost'));
ALTER TABLE commercial.opportunity ADD CONSTRAINT opportunity_expected_monthly_amount_chk CHECK (expected_monthly_amount BETWEEN 0 AND 100000000);
ALTER TABLE commercial.opportunity ADD CONSTRAINT opportunity_expected_one_time_amount_chk CHECK (expected_one_time_amount BETWEEN 0 AND 100000000);
ALTER TABLE commercial.opportunity ADD CONSTRAINT opportunity_win_probability_chk CHECK (win_probability BETWEEN 0 AND 1);
ALTER TABLE commercial.product_order_item ADD CONSTRAINT product_order_item_action_chk CHECK (action IN ('add', 'modify', 'delete', 'suspend', 'resume'));
ALTER TABLE commercial.product_order_item ADD CONSTRAINT product_order_item_quantity_chk CHECK (quantity BETWEEN 1 AND 1000);
ALTER TABLE commercial.product_order_item ADD CONSTRAINT product_order_item_item_status_chk CHECK (item_status IN ('acknowledged', 'rejected', 'pending', 'held', 'in_progress', 'cancelled', 'completed', 'failed', 'assessing_cancellation', 'pending_cancellation'));
ALTER TABLE commercial.product_order_item ADD CONSTRAINT product_order_item_item_price_chk CHECK (item_price BETWEEN 0 AND 100000);
ALTER TABLE commercial.product_price ADD CONSTRAINT product_price_amount_chk CHECK (amount BETWEEN 0 AND 100000);
ALTER TABLE commercial.product_price_alteration ADD CONSTRAINT product_price_alteration_alteration_type_chk CHECK (alteration_type IN ('discount', 'credit', 'waiver'));
ALTER TABLE commercial.product_price_alteration ADD CONSTRAINT product_price_alteration_amount_chk CHECK (amount BETWEEN 0 AND 10000);
ALTER TABLE commercial.product_price_alteration ADD CONSTRAINT product_price_alteration_percentage_chk CHECK (percentage BETWEEN 0 AND 100);
ALTER TABLE network.access_node ADD CONSTRAINT access_node_ports_chk CHECK (ports_in_use <= port_count);
ALTER TABLE network.access_node ADD CONSTRAINT access_node_node_type_chk CHECK (node_type IN ('olt', 'dslam', 'ethernet_aggregation'));
ALTER TABLE network.access_node ADD CONSTRAINT access_node_technology_chk CHECK (technology IN ('gpon', 'xgs_pon', 'vdsl2', 'ethernet'));
ALTER TABLE network.access_node ADD CONSTRAINT access_node_port_count_chk CHECK (port_count BETWEEN 1 AND 100000);
ALTER TABLE network.access_node ADD CONSTRAINT access_node_ports_in_use_chk CHECK (ports_in_use BETWEEN 0 AND 100000);
ALTER TABLE network.access_node ADD CONSTRAINT access_node_administrative_state_chk CHECK (administrative_state IN ('locked', 'unlocked', 'shutdown'));
ALTER TABLE network.access_node ADD CONSTRAINT access_node_operational_state_chk CHECK (operational_state IN ('enable', 'disable'));
ALTER TABLE network.device ADD CONSTRAINT device_device_category_chk CHECK (device_category IN ('smartphone', 'tablet', 'wearable', 'hotspot', 'iot_module'));
ALTER TABLE network.device ADD CONSTRAINT device_ownership_type_chk CHECK (ownership_type IN ('purchased', 'financed', 'leased', 'customer_owned'));
ALTER TABLE network.device ADD CONSTRAINT device_device_status_chk CHECK (device_status IN ('in_stock', 'in_use', 'returned', 'lost_stolen', 'retired'));
ALTER TABLE network.enodeb ADD CONSTRAINT enodeb_tracking_area_code_chk CHECK (tracking_area_code BETWEEN 1 AND 65535);
ALTER TABLE network.gnb ADD CONSTRAINT gnb_tracking_area_code_chk CHECK (tracking_area_code BETWEEN 1 AND 65535);
ALTER TABLE network.gnb ADD CONSTRAINT gnb_deployment_mode_chk CHECK (deployment_mode IN ('nsa', 'sa', 'dual_mode'));
ALTER TABLE network.host ADD CONSTRAINT host_cpu_cores_chk CHECK (cpu_cores BETWEEN 8 AND 256);
ALTER TABLE network.host ADD CONSTRAINT host_memory_gb_chk CHECK (memory_gb BETWEEN 32 AND 4096);
ALTER TABLE network.msisdn ADD CONSTRAINT msisdn_number_type_chk CHECK (number_type IN ('mobile', 'geographic', 'toll_free'));
ALTER TABLE network.msisdn ADD CONSTRAINT msisdn_number_status_chk CHECK (number_status IN ('available', 'reserved', 'assigned', 'ported_out', 'quarantined'));
ALTER TABLE network.router ADD CONSTRAINT router_routing_role_chk CHECK (routing_role IN ('aggregation'));
ALTER TABLE network.router ADD CONSTRAINT router_routing_protocol_chk CHECK (routing_protocol IN ('ospf_isis_bgp'));
ALTER TABLE network.router ADD CONSTRAINT router_max_throughput_gbps_chk CHECK (max_throughput_gbps BETWEEN 10 AND 100000);
ALTER TABLE network.shelf ADD CONSTRAINT shelf_shelf_number_chk CHECK (shelf_number BETWEEN 1 AND 16);
ALTER TABLE network.shelf ADD CONSTRAINT shelf_supported_slot_count_chk CHECK (supported_slot_count BETWEEN 1 AND 32);
ALTER TABLE network.switch ADD CONSTRAINT switch_switching_role_chk CHECK (switching_role IN ('access', 'aggregation', 'data_center'));
ALTER TABLE network.switch ADD CONSTRAINT switch_vlan_capacity_chk CHECK (vlan_capacity BETWEEN 1 AND 4094);
ALTER TABLE service.service_order ADD CONSTRAINT service_order_order_status_chk CHECK (order_status IN ('acknowledged', 'rejected', 'pending', 'held', 'in_progress', 'cancelled', 'completed', 'failed', 'partial', 'assessing_cancellation', 'pending_cancellation'));
ALTER TABLE billing.payment_plan ADD CONSTRAINT payment_plan_installments_chk CHECK (installments_remaining <= number_of_installments);
ALTER TABLE billing.payment_plan ADD CONSTRAINT payment_plan_trade_in_credit_amount_chk CHECK (trade_in_credit_amount BETWEEN 0 AND 10000);
ALTER TABLE billing.payment_plan ADD CONSTRAINT payment_plan_plan_type_chk CHECK (plan_type IN ('device_installment', 'payment_arrangement'));
ALTER TABLE billing.payment_plan ADD CONSTRAINT payment_plan_principal_amount_chk CHECK (principal_amount BETWEEN 0 AND 100000);
ALTER TABLE billing.payment_plan ADD CONSTRAINT payment_plan_installment_amount_chk CHECK (installment_amount BETWEEN 0 AND 100000);
ALTER TABLE billing.payment_plan ADD CONSTRAINT payment_plan_number_of_installments_chk CHECK (number_of_installments BETWEEN 1 AND 60);
ALTER TABLE billing.payment_plan ADD CONSTRAINT payment_plan_installments_remaining_chk CHECK (installments_remaining BETWEEN 0 AND 60);
ALTER TABLE billing.payment_plan ADD CONSTRAINT payment_plan_plan_status_chk CHECK (plan_status IN ('active', 'paid_off', 'accelerated', 'defaulted', 'cancelled'));
ALTER TABLE charging.balance_top_up ADD CONSTRAINT balance_top_up_top_up_channel_chk CHECK (top_up_channel IN ('retail_voucher', 'card_online', 'app', 'auto_refill', 'store', 'partner_retailer'));
ALTER TABLE charging.balance_top_up ADD CONSTRAINT balance_top_up_amount_chk CHECK (amount BETWEEN 0 AND 10000);
ALTER TABLE charging.balance_top_up ADD CONSTRAINT balance_top_up_top_up_status_chk CHECK (top_up_status IN ('requested', 'confirmed', 'failed', 'cancelled'));
ALTER TABLE intent.intent ADD CONSTRAINT intent_one_network_target_chk CHECK ((access_node_id is not null and radio_cell_id is null) or (access_node_id is null and radio_cell_id is not null));
ALTER TABLE intent.intent ADD CONSTRAINT intent_objective_chk CHECK (objective IN ('restore_availability', 'reduce_congestion'));
ALTER TABLE intent.intent ADD CONSTRAINT intent_target_utilization_pct_chk CHECK (target_utilization_pct BETWEEN 30 AND 80);
ALTER TABLE intent.intent ADD CONSTRAINT intent_intent_status_chk CHECK (intent_status IN ('active', 'retired'));
ALTER TABLE network.access_node_performance_daily ADD CONSTRAINT access_node_performance_daily_traffic_gb_chk CHECK (traffic_gb BETWEEN 0 AND 10000000);
ALTER TABLE network.access_node_performance_daily ADD CONSTRAINT access_node_performance_daily_peak_uplink_utilization_pct_chk CHECK (peak_uplink_utilization_pct BETWEEN 0 AND 100);
ALTER TABLE network.access_node_performance_daily ADD CONSTRAINT access_node_performance_daily_availability_pct_chk CHECK (availability_pct BETWEEN 0 AND 100);
ALTER TABLE network.access_node_performance_daily ADD CONSTRAINT access_node_performance_daily_avg_latency_ms_chk CHECK (avg_latency_ms BETWEEN 0 AND 5000);
ALTER TABLE network.dslam ADD CONSTRAINT dslam_dsl_technology_chk CHECK (dsl_technology IN ('vdsl2'));
ALTER TABLE network.imei ADD CONSTRAINT imei_registration_status_chk CHECK (registration_status IN ('registered', 'blocked'));
ALTER TABLE network.imei ADD CONSTRAINT imei_block_reason_chk CHECK (block_reason IN ('lost_stolen'));
ALTER TABLE network.lte_cell ADD CONSTRAINT lte_cell_duplex_mode_chk CHECK (duplex_mode IN ('fdd', 'tdd'));
ALTER TABLE network.nr_cell ADD CONSTRAINT nr_cell_numerology_chk CHECK (numerology BETWEEN 0 AND 4);
ALTER TABLE network.nr_cell ADD CONSTRAINT nr_cell_duplex_mode_chk CHECK (duplex_mode IN ('fdd', 'tdd'));
ALTER TABLE network.olt ADD CONSTRAINT olt_pon_technology_chk CHECK (pon_technology IN ('gpon', 'xgs_pon'));
ALTER TABLE network.olt ADD CONSTRAINT olt_max_subscribers_per_pon_chk CHECK (max_subscribers_per_pon BETWEEN 16 AND 128);
ALTER TABLE network.sim ADD CONSTRAINT sim_sim_type_chk CHECK (sim_type IN ('physical', 'esim'));
ALTER TABLE network.sim ADD CONSTRAINT sim_sim_status_chk CHECK (sim_status IN ('in_stock', 'active', 'suspended', 'swapped', 'retired'));
ALTER TABLE network.slot ADD CONSTRAINT slot_slot_number_chk CHECK (slot_number BETWEEN 1 AND 32);
ALTER TABLE network.slot ADD CONSTRAINT slot_slot_type_chk CHECK (slot_type IN ('line_card', 'control_card'));
ALTER TABLE network.virtual_machine ADD CONSTRAINT virtual_machine_workload_role_chk CHECK (workload_role IN ('packet_core', 'kubernetes_worker'));
ALTER TABLE network.virtual_machine ADD CONSTRAINT virtual_machine_vcpu_count_chk CHECK (vcpu_count BETWEEN 1 AND 64);
ALTER TABLE network.virtual_machine ADD CONSTRAINT virtual_machine_memory_gb_chk CHECK (memory_gb BETWEEN 1 AND 256);
ALTER TABLE network.virtual_machine ADD CONSTRAINT virtual_machine_operating_system_chk CHECK (operating_system IN ('linux'));
ALTER TABLE operations.alarm ADD CONSTRAINT alarm_one_resource_chk CHECK ((radio_cell_id IS NULL) <> (access_node_id IS NULL));
ALTER TABLE operations.alarm ADD CONSTRAINT alarm_alarm_type_chk CHECK (alarm_type IN ('communications_alarm', 'processing_error_alarm', 'environmental_alarm', 'quality_of_service_alarm', 'equipment_alarm'));
ALTER TABLE operations.alarm ADD CONSTRAINT alarm_probable_cause_chk CHECK (probable_cause IN ('power_problem', 'loss_of_signal', 'equipment_malfunction', 'high_temperature', 'threshold_crossed', 'software_error'));
ALTER TABLE operations.alarm ADD CONSTRAINT alarm_perceived_severity_chk CHECK (perceived_severity IN ('critical', 'major', 'minor', 'warning', 'indeterminate', 'cleared'));
ALTER TABLE service.customer_facing_service ADD CONSTRAINT customer_facing_service_service_status_chk CHECK (service_status IN ('feasibility_checked', 'designed', 'reserved', 'inactive', 'active', 'terminated'));
ALTER TABLE analytics.churn_event ADD CONSTRAINT churn_event_churn_type_chk CHECK (churn_type IN ('voluntary', 'involuntary', 'port_out', 'migration'));
ALTER TABLE analytics.churn_event ADD CONSTRAINT churn_event_product_line_chk CHECK (product_line IN ('mobility', 'home_internet', 'voice', 'business_connectivity'));
ALTER TABLE analytics.churn_event ADD CONSTRAINT churn_event_reason_code_chk CHECK (reason_code IN ('price', 'coverage', 'service_quality', 'moved', 'competitor_offer', 'non_payment', 'other'));
ALTER TABLE analytics.service_daily_snapshot ADD CONSTRAINT service_daily_snapshot_service_status_chk CHECK (service_status IN ('active', 'inactive', 'terminated'));
ALTER TABLE billing.bill_item ADD CONSTRAINT bill_item_rate_type_chk CHECK (rate_type IN ('recurring', 'usage', 'one_time', 'installment', 'discount', 'tax', 'fee', 'adjustment'));
ALTER TABLE billing.bill_item ADD CONSTRAINT bill_item_charge_subtype_chk CHECK (charge_subtype IN ('plan_fee', 'overage', 'roaming', 'international', 'device_installment', 'equipment_fee', 'activation_fee', 'upgrade_fee', 'late_fee', 'autopay_discount', 'promotional_discount', 'federal_usf', 'e911', 'state_sales_tax', 'local_sales_tax', 'regulatory_recovery_fee', 'administrative_fee'));
ALTER TABLE billing.bill_item ADD CONSTRAINT bill_item_amount_chk CHECK (amount BETWEEN -100000 AND 1000000);
ALTER TABLE commercial.service_level_agreement ADD CONSTRAINT service_level_agreement_metric_chk CHECK (metric IN ('availability_pct', 'mean_time_to_repair_hours', 'latency_ms', 'packet_loss_pct'));
ALTER TABLE commercial.service_level_agreement ADD CONSTRAINT service_level_agreement_credit_pct_per_breach_chk CHECK (credit_pct_per_breach BETWEEN 0 AND 100);
ALTER TABLE commercial.service_level_agreement ADD CONSTRAINT service_level_agreement_max_credit_pct_per_month_chk CHECK (max_credit_pct_per_month BETWEEN 0 AND 100);
ALTER TABLE intent.intent_target ADD CONSTRAINT intent_target_one_network_target_chk CHECK ((access_node_id is not null and radio_cell_id is null) or (access_node_id is null and radio_cell_id is not null));
ALTER TABLE intent.intent_target ADD CONSTRAINT intent_target_target_type_chk CHECK (target_type IN ('network_element'));
ALTER TABLE network.card ADD CONSTRAINT card_card_type_chk CHECK (card_type IN ('line_card', 'control_card'));
ALTER TABLE network.card ADD CONSTRAINT card_port_capacity_chk CHECK (port_capacity BETWEEN 1 AND 128);
ALTER TABLE network.kubernetes_node ADD CONSTRAINT kubernetes_node_kubernetes_version_chk CHECK (kubernetes_version IN ('1.31', '1.32'));
ALTER TABLE network.mobile_core_node ADD CONSTRAINT mobile_core_node_core_function_chk CHECK (core_function IN ('amf', 'smf', 'upf', 'mme', 'hss', 'pgw'));
ALTER TABLE network.mobile_core_node ADD CONSTRAINT mobile_core_node_supported_generation_chk CHECK (supported_generation IN ('5g', '4g'));
ALTER TABLE network.mobile_core_node ADD CONSTRAINT mobile_core_node_administrative_state_chk CHECK (administrative_state IN ('unlocked', 'locked'));
ALTER TABLE network.splitter ADD CONSTRAINT splitter_splitter_number_chk CHECK (splitter_number BETWEEN 1 AND 32);
ALTER TABLE network.splitter ADD CONSTRAINT splitter_split_ratio_chk CHECK (split_ratio BETWEEN 16 AND 128);
ALTER TABLE network.splitter ADD CONSTRAINT splitter_insertion_loss_db_chk CHECK (insertion_loss_db BETWEEN 10 AND 25);
ALTER TABLE operations.alarm_correlation ADD CONSTRAINT alarm_correlation_correlation_status_chk CHECK (correlation_status IN ('primary', 'correlated', 'suppressed_duplicate'));
ALTER TABLE operations.alarm_correlation ADD CONSTRAINT alarm_correlation_correlation_reason_chk CHECK (correlation_reason IN ('first_incident_alarm', 'shared_incident', 'repeated_resource_cause_window'));
ALTER TABLE operations.alarm_observation ADD CONSTRAINT alarm_observation_delivery_sequence_chk CHECK (delivery_sequence BETWEEN 1 AND 2);
ALTER TABLE operations.fraud_case ADD CONSTRAINT fraud_case_fraud_type_chk CHECK (fraud_type IN ('subscription_fraud', 'sim_swap', 'account_takeover', 'device_fraud', 'international_revenue_share', 'payment_fraud'));
ALTER TABLE operations.fraud_case ADD CONSTRAINT fraud_case_detection_source_chk CHECK (detection_source IN ('rule', 'model', 'customer_report', 'partner'));
ALTER TABLE operations.fraud_case ADD CONSTRAINT fraud_case_case_status_chk CHECK (case_status IN ('open', 'investigating', 'confirmed', 'false_positive', 'closed'));
ALTER TABLE operations.fraud_case ADD CONSTRAINT fraud_case_loss_amount_chk CHECK (loss_amount BETWEEN 0 AND 100000000);
ALTER TABLE operations.incident_impact ADD CONSTRAINT incident_impact_impact_type_chk CHECK (impact_type IN ('outage', 'degradation'));
ALTER TABLE operations.sim_swap_event ADD CONSTRAINT sim_swap_event_request_channel_chk CHECK (request_channel IN ('store', 'call_center', 'online', 'app'));
ALTER TABLE operations.sim_swap_event ADD CONSTRAINT sim_swap_event_verification_method_chk CHECK (verification_method IN ('pin', 'one_time_code', 'id_check', 'none'));
ALTER TABLE policy.policy ADD CONSTRAINT policy_policy_mode_chk CHECK (policy_mode IN ('observe', 'recommend', 'execute'));
ALTER TABLE policy.policy ADD CONSTRAINT policy_allowed_action_chk CHECK (allowed_action IN ('rebalance_traffic', 'restart_interface'));
ALTER TABLE service.mobile_service_performance_daily ADD CONSTRAINT mobile_service_performance_daily_metric_coverage_chk CHECK (observed_seconds>0 and availability_observed_seconds<=observed_seconds and throughput_observed_seconds<=observed_seconds and drop_observed_seconds<=observed_seconds);
ALTER TABLE service.mobile_service_performance_daily ADD CONSTRAINT mobile_service_performance_daily_observed_seconds_chk CHECK (observed_seconds BETWEEN 0 AND 86400);
ALTER TABLE service.mobile_service_performance_daily ADD CONSTRAINT mobile_service_performance_daily_sample_count_chk CHECK (sample_count BETWEEN 1 AND 1000000);
ALTER TABLE service.mobile_service_performance_daily ADD CONSTRAINT mobile_service_performance_daily_availability_pct_chk CHECK (availability_pct BETWEEN 0 AND 100);
ALTER TABLE service.mobile_service_performance_daily ADD CONSTRAINT mobile_service_performance_daily_availability_observed_seconds_chk CHECK (availability_observed_seconds BETWEEN 0 AND 86400);
ALTER TABLE service.mobile_service_performance_daily ADD CONSTRAINT mobile_service_performance_daily_avg_user_throughput_mbps_chk CHECK (avg_user_throughput_mbps BETWEEN 0 AND 100000);
ALTER TABLE service.mobile_service_performance_daily ADD CONSTRAINT mobile_service_performance_daily_throughput_observed_seconds_chk CHECK (throughput_observed_seconds BETWEEN 0 AND 86400);
ALTER TABLE service.mobile_service_performance_daily ADD CONSTRAINT mobile_service_performance_daily_dropped_call_rate_chk CHECK (dropped_call_rate BETWEEN 0 AND 1);
ALTER TABLE service.mobile_service_performance_daily ADD CONSTRAINT mobile_service_performance_daily_drop_observed_seconds_chk CHECK (drop_observed_seconds BETWEEN 0 AND 86400);
ALTER TABLE service.resource_facing_service ADD CONSTRAINT resource_facing_service_service_status_chk CHECK (service_status IN ('feasibility_checked', 'designed', 'reserved', 'inactive', 'active', 'terminated'));
ALTER TABLE service.service_order_item ADD CONSTRAINT service_order_item_action_chk CHECK (action IN ('add', 'modify', 'delete', 'no_change'));
ALTER TABLE service.service_order_item ADD CONSTRAINT service_order_item_item_status_chk CHECK (item_status IN ('acknowledged', 'rejected', 'pending', 'held', 'in_progress', 'cancelled', 'completed', 'failed', 'assessing_cancellation', 'pending_cancellation'));
ALTER TABLE service.service_performance_daily ADD CONSTRAINT service_performance_daily_avg_download_mbps_chk CHECK (avg_download_mbps BETWEEN 0 AND 10000);
ALTER TABLE service.service_performance_daily ADD CONSTRAINT service_performance_daily_sold_download_mbps_chk CHECK (sold_download_mbps BETWEEN 0 AND 10000);
ALTER TABLE service.service_performance_daily ADD CONSTRAINT service_performance_daily_avg_latency_ms_chk CHECK (avg_latency_ms BETWEEN 0 AND 5000);
ALTER TABLE service.service_performance_daily ADD CONSTRAINT service_performance_daily_availability_pct_chk CHECK (availability_pct BETWEEN 0 AND 100);
ALTER TABLE service.service_performance_daily ADD CONSTRAINT service_performance_daily_dropped_call_rate_chk CHECK (dropped_call_rate BETWEEN 0 AND 1);
ALTER TABLE service.service_problem ADD CONSTRAINT service_problem_problem_category_chk CHECK (problem_category IN ('no_service', 'slow_speed', 'dropped_calls', 'intermittent', 'configuration'));
ALTER TABLE service.service_problem ADD CONSTRAINT service_problem_impact_level_chk CHECK (impact_level IN ('critical', 'major', 'minor'));
ALTER TABLE service.service_problem ADD CONSTRAINT service_problem_problem_status_chk CHECK (problem_status IN ('submitted', 'rejected', 'acknowledged', 'in_progress', 'held', 'pending', 'resolved', 'closed', 'cancelled'));
ALTER TABLE usage.broadband_usage_daily ADD CONSTRAINT broadband_usage_daily_download_gb_chk CHECK (download_gb BETWEEN 0 AND 100000);
ALTER TABLE usage.broadband_usage_daily ADD CONSTRAINT broadband_usage_daily_upload_gb_chk CHECK (upload_gb BETWEEN 0 AND 100000);
ALTER TABLE usage.broadband_usage_daily ADD CONSTRAINT broadband_usage_daily_peak_download_mbps_chk CHECK (peak_download_mbps BETWEEN 0 AND 100000);
ALTER TABLE usage.fixed_voice_usage_record ADD CONSTRAINT fixed_voice_usage_record_call_type_chk CHECK (call_type IN ('local', 'long_distance', 'international', 'toll_free', 'emergency'));
ALTER TABLE usage.fixed_voice_usage_record ADD CONSTRAINT fixed_voice_usage_record_duration_seconds_chk CHECK (duration_seconds BETWEEN 0 AND 86400);
ALTER TABLE usage.mobile_usage_record ADD CONSTRAINT mobile_usage_record_usage_type_chk CHECK (usage_type IN ('voice', 'sms', 'mms', 'data'));
ALTER TABLE usage.mobile_usage_record ADD CONSTRAINT mobile_usage_record_duration_seconds_chk CHECK (duration_seconds BETWEEN 0 AND 86400);
ALTER TABLE usage.mobile_usage_record ADD CONSTRAINT mobile_usage_record_data_volume_mb_chk CHECK (data_volume_mb BETWEEN 0 AND 1000000);
ALTER TABLE usage.mobile_usage_record ADD CONSTRAINT mobile_usage_record_destination_type_chk CHECK (destination_type IN ('on_net', 'off_net', 'international', 'toll_free'));
ALTER TABLE usage.mobile_usage_record ADD CONSTRAINT mobile_usage_record_usage_status_chk CHECK (usage_status IN ('received', 'rejected', 'recycled', 'guided', 'rated', 'rerated', 'billed'));
ALTER TABLE usage.roaming_usage_record ADD CONSTRAINT roaming_usage_record_usage_type_chk CHECK (usage_type IN ('voice', 'sms', 'data'));
ALTER TABLE usage.roaming_usage_record ADD CONSTRAINT roaming_usage_record_duration_seconds_chk CHECK (duration_seconds BETWEEN 0 AND 86400);
ALTER TABLE usage.roaming_usage_record ADD CONSTRAINT roaming_usage_record_data_volume_mb_chk CHECK (data_volume_mb BETWEEN 0 AND 1000000);
ALTER TABLE usage.roaming_usage_record ADD CONSTRAINT roaming_usage_record_wholesale_charge_chk CHECK (wholesale_charge BETWEEN 0 AND 100000);
ALTER TABLE ai.model ADD CONSTRAINT model_model_type_chk CHECK (model_type IN ('regression'));
ALTER TABLE ai.model ADD CONSTRAINT model_prediction_target_chk CHECK (prediction_target IN ('utilization_pct'));
ALTER TABLE ai.recommendation ADD CONSTRAINT recommendation_confidence_chk CHECK (confidence BETWEEN 0 AND 1);
ALTER TABLE automation.automation_workflow ADD CONSTRAINT automation_workflow_workflow_state_chk CHECK (workflow_state IN ('active'));
ALTER TABLE charging.rating_event ADD CONSTRAINT rating_event_source_kind_chk CHECK (source_kind IN ('mobile', 'roaming', 'fixed_voice', 'broadband'));
ALTER TABLE charging.rating_event ADD CONSTRAINT rating_event_quantity_chk CHECK (quantity BETWEEN 0 AND 1000000);
ALTER TABLE charging.rating_event ADD CONSTRAINT rating_event_included_quantity_chk CHECK (included_quantity BETWEEN 0 AND 1000000);
ALTER TABLE charging.rating_event ADD CONSTRAINT rating_event_chargeable_quantity_chk CHECK (chargeable_quantity BETWEEN 0 AND 1000000);
ALTER TABLE charging.rating_event ADD CONSTRAINT rating_event_expected_amount_chk CHECK (expected_amount BETWEEN 0 AND 1000000);
ALTER TABLE charging.rating_event ADD CONSTRAINT rating_event_rating_reason_chk CHECK (rating_reason IN ('included', 'zero_usage', 'zero_price', 'rejected', 'chargeable'));
ALTER TABLE intent.intent_goal ADD CONSTRAINT intent_goal_metric_name_chk CHECK (metric_name IN ('utilization_pct'));
ALTER TABLE intent.intent_goal ADD CONSTRAINT intent_goal_comparison_operator_chk CHECK (comparison_operator IN ('lte'));
ALTER TABLE intent.intent_goal ADD CONSTRAINT intent_goal_target_value_chk CHECK (target_value BETWEEN 0 AND 100);
ALTER TABLE knowledge.knowledge_source ADD CONSTRAINT knowledge_source_source_type_chk CHECK (source_type IN ('operator_runbook'));
ALTER TABLE network.container ADD CONSTRAINT container_application_type_chk CHECK (application_type IN ('telemetry_collector', 'policy_engine', 'assurance_analytics'));
ALTER TABLE network.container ADD CONSTRAINT container_cpu_limit_cores_chk CHECK (cpu_limit_cores BETWEEN 0.1 AND 8);
ALTER TABLE network.container ADD CONSTRAINT container_memory_limit_mb_chk CHECK (memory_limit_mb BETWEEN 128 AND 16384);
ALTER TABLE network.number_portability_request ADD CONSTRAINT number_portability_request_direction_chk CHECK (direction IN ('port_in', 'port_out'));
ALTER TABLE network.number_portability_request ADD CONSTRAINT number_portability_request_request_status_chk CHECK (request_status IN ('submitted', 'confirmed', 'completed', 'rejected', 'cancelled'));
ALTER TABLE network.number_portability_request ADD CONSTRAINT number_portability_request_rejection_reason_chk CHECK (rejection_reason IN ('account_mismatch', 'pin_mismatch', 'number_not_found', 'other'));
ALTER TABLE network.ont ADD CONSTRAINT ont_ethernet_port_count_chk CHECK (ethernet_port_count BETWEEN 1 AND 8);
ALTER TABLE network.port ADD CONSTRAINT port_port_number_chk CHECK (port_number BETWEEN 1 AND 100000);
ALTER TABLE network.port ADD CONSTRAINT port_capacity_mbps_chk CHECK (capacity_mbps BETWEEN 1 AND 1000000);
ALTER TABLE network.port ADD CONSTRAINT port_operational_state_chk CHECK (operational_state IN ('enable', 'disable'));
ALTER TABLE operations.customer_interaction ADD CONSTRAINT customer_interaction_channel_chk CHECK (channel IN ('call_center', 'chat', 'app', 'store', 'social', 'email', 'ivr'));
ALTER TABLE operations.customer_interaction ADD CONSTRAINT customer_interaction_direction_chk CHECK (direction IN ('inbound', 'outbound'));
ALTER TABLE operations.customer_interaction ADD CONSTRAINT customer_interaction_interaction_reason_chk CHECK (interaction_reason IN ('billing', 'technical', 'sales', 'plan_change', 'device', 'moving', 'cancellation', 'other'));
ALTER TABLE operations.customer_interaction ADD CONSTRAINT customer_interaction_interaction_outcome_chk CHECK (interaction_outcome IN ('resolved', 'transferred', 'ticket_created', 'abandoned'));
ALTER TABLE policy.policy_rule ADD CONSTRAINT policy_rule_rule_type_chk CHECK (rule_type IN ('automation_authorization'));
ALTER TABLE policy.policy_rule ADD CONSTRAINT policy_rule_allowed_action_chk CHECK (allowed_action IN ('rebalance_traffic', 'restart_interface'));
ALTER TABLE policy.policy_rule ADD CONSTRAINT policy_rule_minimum_confidence_chk CHECK (minimum_confidence BETWEEN 0 AND 1);
ALTER TABLE policy.policy_rule ADD CONSTRAINT policy_rule_rule_priority_chk CHECK (rule_priority BETWEEN 1 AND 100);
ALTER TABLE service.mobile_quality_sample ADD CONSTRAINT mobile_quality_sample_positive_exposure_chk CHECK (observed_seconds>0);
ALTER TABLE service.mobile_quality_sample ADD CONSTRAINT mobile_quality_sample_observed_seconds_chk CHECK (observed_seconds BETWEEN 0 AND 86400);
ALTER TABLE service.service ADD CONSTRAINT service_subtype_present_chk CHECK (customer_facing_service_id is not null or resource_facing_service_id is not null);
ALTER TABLE service.service ADD CONSTRAINT service_subtype_exclusive_chk CHECK (customer_facing_service_id is null or resource_facing_service_id is null);
ALTER TABLE service.service ADD CONSTRAINT service_service_layer_chk CHECK (service_layer IN ('customer_facing', 'resource_facing'));
ALTER TABLE service.service ADD CONSTRAINT service_service_status_chk CHECK (service_status IN ('feasibility_checked', 'designed', 'reserved', 'inactive', 'active', 'terminated'));
ALTER TABLE usage.source_observation ADD CONSTRAINT source_observation_delivery_sequence_chk CHECK (delivery_sequence BETWEEN 1 AND 10);
ALTER TABLE agentic.agent ADD CONSTRAINT agent_agent_type_chk CHECK (agent_type IN ('remediator', 'supervisor'));
ALTER TABLE agentic.agent ADD CONSTRAINT agent_agent_state_chk CHECK (agent_state IN ('active'));
ALTER TABLE ai.model_version ADD CONSTRAINT model_version_version_number_chk CHECK (version_number BETWEEN 1 AND 1000);
ALTER TABLE ai.model_version ADD CONSTRAINT model_version_deployment_state_chk CHECK (deployment_state IN ('production'));
ALTER TABLE automation.automation_action ADD CONSTRAINT automation_action_action_type_chk CHECK (action_type IN ('rebalance_traffic', 'restart_interface'));
ALTER TABLE automation.automation_action ADD CONSTRAINT automation_action_execution_status_chk CHECK (execution_status IN ('succeeded', 'failed'));
ALTER TABLE automation.automation_action ADD CONSTRAINT automation_action_action_scope_chk CHECK (action_scope IN ('network_element'));
ALTER TABLE charging.balance_transaction ADD CONSTRAINT balance_transaction_transaction_type_chk CHECK (transaction_type IN ('top_up', 'usage_debit', 'opening_reconciliation'));
ALTER TABLE charging.balance_transaction ADD CONSTRAINT balance_transaction_signed_amount_chk CHECK (signed_amount BETWEEN -1000000000000 AND 1000000000000);
ALTER TABLE charging.balance_transaction ADD CONSTRAINT balance_transaction_unit_of_measure_chk CHECK (unit_of_measure IN ('usd', 'gb', 'minute', 'message'));
ALTER TABLE intent.intent_constraint ADD CONSTRAINT intent_constraint_constraint_type_chk CHECK (constraint_type IN ('action_duration_limit'));
ALTER TABLE intent.intent_constraint ADD CONSTRAINT intent_constraint_maximum_seconds_chk CHECK (maximum_seconds BETWEEN 1 AND 3600);
ALTER TABLE knowledge.knowledge_object ADD CONSTRAINT knowledge_object_object_type_chk CHECK (object_type IN ('runbook', 'policy_guide'));
ALTER TABLE knowledge.knowledge_object ADD CONSTRAINT knowledge_object_version_number_chk CHECK (version_number BETWEEN 1 AND 1000);
ALTER TABLE network.interface ADD CONSTRAINT interface_interface_number_chk CHECK (interface_number BETWEEN 1 AND 128);
ALTER TABLE network.interface ADD CONSTRAINT interface_interface_type_chk CHECK (interface_type IN ('ethernet'));
ALTER TABLE network.interface ADD CONSTRAINT interface_speed_mbps_chk CHECK (speed_mbps BETWEEN 1 AND 1000000);
ALTER TABLE network.interface ADD CONSTRAINT interface_mtu_bytes_chk CHECK (mtu_bytes BETWEEN 576 AND 9216);
ALTER TABLE network.interface ADD CONSTRAINT interface_administrative_state_chk CHECK (administrative_state IN ('unlocked', 'locked'));
ALTER TABLE network.link ADD CONSTRAINT link_capacity_mbps_chk CHECK (capacity_mbps BETWEEN 1 AND 1000000);
ALTER TABLE operations.trouble_ticket ADD CONSTRAINT trouble_ticket_ticket_type_chk CHECK (ticket_type IN ('technical', 'billing', 'order', 'device', 'general'));
ALTER TABLE operations.trouble_ticket ADD CONSTRAINT trouble_ticket_priority_chk CHECK (priority IN ('low', 'medium', 'high', 'critical'));
ALTER TABLE operations.trouble_ticket ADD CONSTRAINT trouble_ticket_ticket_status_chk CHECK (ticket_status IN ('acknowledged', 'rejected', 'pending', 'held', 'in_progress', 'cancelled', 'closed', 'resolved'));
ALTER TABLE operations.trouble_ticket ADD CONSTRAINT trouble_ticket_resolution_code_chk CHECK (resolution_code IN ('fixed_remotely', 'technician_dispatched', 'device_replaced', 'credit_issued', 'no_fault_found', 'customer_education'));
ALTER TABLE policy.policy_decision ADD CONSTRAINT policy_decision_decision_chk CHECK (decision IN ('permit', 'recommend', 'deny'));
ALTER TABLE policy.policy_decision ADD CONSTRAINT policy_decision_reason_code_chk CHECK (reason_code IN ('execution_allowed', 'recommendation_only', 'observation_only', 'confidence_below_threshold'));
ALTER TABLE revenue_assurance.reconciliation_result ADD CONSTRAINT reconciliation_result_expected_amount_chk CHECK (expected_amount BETWEEN 0 AND 1000000);
ALTER TABLE revenue_assurance.reconciliation_result ADD CONSTRAINT reconciliation_result_billed_amount_chk CHECK (billed_amount BETWEEN 0 AND 1000000);
ALTER TABLE revenue_assurance.reconciliation_result ADD CONSTRAINT reconciliation_result_unbilled_amount_chk CHECK (unbilled_amount BETWEEN 0 AND 1000000);
ALTER TABLE revenue_assurance.reconciliation_result ADD CONSTRAINT reconciliation_result_reconciliation_status_chk CHECK (reconciliation_status IN ('included', 'zero_charge', 'pending', 'billed', 'missing_charge'));
ALTER TABLE revenue_assurance.usage_charge_allocation ADD CONSTRAINT usage_charge_allocation_allocated_amount_chk CHECK (allocated_amount BETWEEN 0 AND 1000000);
ALTER TABLE service.service_activation_task ADD CONSTRAINT service_activation_task_task_type_chk CHECK (task_type IN ('validate', 'provision', 'verify'));
ALTER TABLE service.service_activation_task ADD CONSTRAINT service_activation_task_task_sequence_chk CHECK (task_sequence BETWEEN 1 AND 3);
ALTER TABLE service.service_activation_task ADD CONSTRAINT service_activation_task_task_status_chk CHECK (task_status IN ('pending', 'in_progress', 'completed', 'failed', 'cancelled'));
ALTER TABLE service.service_quality_measurement ADD CONSTRAINT service_quality_measurement_one_quality_source_chk CHECK ((measurement_scope='service' and service_performance_service_id is not null and service_performance_service_id=customer_facing_service_id and mobile_service_performance_daily_id is null and observed_seconds is null) or (measurement_scope='serving_cell_proxy' and service_performance_service_id is null and mobile_service_performance_daily_id is not null and observed_seconds is not null and observed_seconds>0));
ALTER TABLE service.service_quality_measurement ADD CONSTRAINT service_quality_measurement_metric_name_chk CHECK (metric_name IN ('download_throughput', 'latency', 'availability', 'dropped_call_rate'));
ALTER TABLE service.service_quality_measurement ADD CONSTRAINT service_quality_measurement_metric_value_chk CHECK (metric_value BETWEEN 0 AND 10000);
ALTER TABLE service.service_quality_measurement ADD CONSTRAINT service_quality_measurement_unit_of_measure_chk CHECK (unit_of_measure IN ('mbps', 'millisecond', 'percent', 'ratio'));
ALTER TABLE service.service_quality_measurement ADD CONSTRAINT service_quality_measurement_threshold_value_chk CHECK (threshold_value BETWEEN 0 AND 10000);
ALTER TABLE service.service_quality_measurement ADD CONSTRAINT service_quality_measurement_breach_direction_chk CHECK (breach_direction IN ('below', 'above'));
ALTER TABLE service.service_quality_measurement ADD CONSTRAINT service_quality_measurement_measurement_scope_chk CHECK (measurement_scope IN ('service', 'serving_cell_proxy'));
ALTER TABLE service.service_quality_measurement ADD CONSTRAINT service_quality_measurement_observed_seconds_chk CHECK (observed_seconds BETWEEN 0 AND 86400);
ALTER TABLE service.service_relationship ADD CONSTRAINT service_relationship_relationship_type_chk CHECK (relationship_type IN ('realized_by'));
ALTER TABLE usage.usage_record ADD CONSTRAINT usage_record_source_kind_chk CHECK (source_kind IN ('mobile', 'roaming', 'fixed_voice', 'broadband'));
ALTER TABLE usage.usage_record ADD CONSTRAINT usage_record_usage_type_chk CHECK (usage_type IN ('voice', 'sms', 'mms', 'data', 'broadband_daily'));
ALTER TABLE usage.usage_record ADD CONSTRAINT usage_record_usage_status_chk CHECK (usage_status IN ('received', 'rejected', 'recycled', 'guided', 'rated', 'rerated', 'billed'));
ALTER TABLE usage.usage_record ADD CONSTRAINT usage_record_duration_seconds_chk CHECK (duration_seconds BETWEEN 0 AND 86400);
ALTER TABLE usage.usage_record ADD CONSTRAINT usage_record_data_volume_mb_chk CHECK (data_volume_mb BETWEEN 0 AND 1000000000000);
ALTER TABLE agentic.agent_role ADD CONSTRAINT agent_role_role_name_chk CHECK (role_name IN ('remediator', 'supervisor'));
ALTER TABLE agentic.agent_role ADD CONSTRAINT agent_role_permission_scope_chk CHECK (permission_scope IN ('policy_governed_network_operations'));
ALTER TABLE ai.feature ADD CONSTRAINT feature_feature_name_chk CHECK (feature_name IN ('utilization_pct'));
ALTER TABLE ai.feature ADD CONSTRAINT feature_feature_type_chk CHECK (feature_type IN ('double'));
ALTER TABLE ai.feature ADD CONSTRAINT feature_unit_of_measure_chk CHECK (unit_of_measure IN ('percent'));
ALTER TABLE ai.model_inference ADD CONSTRAINT model_inference_observed_utilization_pct_chk CHECK (observed_utilization_pct BETWEEN 0 AND 100);
ALTER TABLE ai.model_inference ADD CONSTRAINT model_inference_predicted_utilization_pct_chk CHECK (predicted_utilization_pct BETWEEN 0 AND 100);
ALTER TABLE ai.model_inference ADD CONSTRAINT model_inference_confidence_chk CHECK (confidence BETWEEN 0 AND 1);
ALTER TABLE ai.model_inference ADD CONSTRAINT model_inference_inference_state_chk CHECK (inference_state IN ('completed'));
ALTER TABLE ai.model_inference ADD CONSTRAINT model_inference_latency_ms_chk CHECK (latency_ms BETWEEN 1 AND 100000);
ALTER TABLE billing.adjustment ADD CONSTRAINT adjustment_adjustment_type_chk CHECK (adjustment_type IN ('credit', 'debit', 'dispute_credit', 'goodwill_credit', 'outage_credit', 'sla_credit'));
ALTER TABLE billing.adjustment ADD CONSTRAINT adjustment_amount_chk CHECK (amount BETWEEN -1000000 AND 1000000);
ALTER TABLE intent.intent_execution ADD CONSTRAINT intent_execution_execution_state_chk CHECK (execution_state IN ('succeeded', 'failed'));
ALTER TABLE intent.intent_outcome ADD CONSTRAINT intent_outcome_before_utilization_pct_chk CHECK (before_utilization_pct BETWEEN 0 AND 100);
ALTER TABLE intent.intent_outcome ADD CONSTRAINT intent_outcome_after_utilization_pct_chk CHECK (after_utilization_pct BETWEEN 0 AND 100);
ALTER TABLE knowledge.knowledge_relationship ADD CONSTRAINT knowledge_relationship_relationship_type_chk CHECK (relationship_type IN ('governed_by'));
ALTER TABLE network.circuit ADD CONSTRAINT circuit_capacity_mbps_chk CHECK (capacity_mbps BETWEEN 1 AND 1000000);
ALTER TABLE network.circuit ADD CONSTRAINT circuit_circuit_type_chk CHECK (circuit_type IN ('ethernet_private_line'));
ALTER TABLE network.circuit ADD CONSTRAINT circuit_protection_type_chk CHECK (protection_type IN ('unprotected'));
ALTER TABLE operations.nps_survey ADD CONSTRAINT nps_survey_survey_type_chk CHECK (survey_type IN ('nps', 'csat', 'ces'));
ALTER TABLE operations.nps_survey ADD CONSTRAINT nps_survey_score_chk CHECK (score BETWEEN 0 AND 10);
ALTER TABLE operations.trouble_ticket_status_history ADD CONSTRAINT trouble_ticket_status_history_ticket_status_chk CHECK (ticket_status IN ('acknowledged', 'rejected', 'pending', 'held', 'in_progress', 'cancelled', 'closed', 'resolved'));
ALTER TABLE operations.work_order ADD CONSTRAINT work_order_work_order_type_chk CHECK (work_order_type IN ('install', 'repair', 'disconnect', 'equipment_swap', 'site_maintenance'));
ALTER TABLE operations.work_order ADD CONSTRAINT work_order_work_order_status_chk CHECK (work_order_status IN ('acknowledged', 'rejected', 'pending', 'held', 'in_progress', 'cancelled', 'completed', 'failed', 'partial'));
ALTER TABLE operations.work_order ADD CONSTRAINT work_order_outcome_code_chk CHECK (outcome_code IN ('completed_first_visit', 'repeat_visit_needed', 'customer_not_home', 'access_denied', 'parts_missing'));
ALTER TABLE policy.policy_exception ADD CONSTRAINT policy_exception_exception_type_chk CHECK (exception_type IN ('automatic_execution_disabled'));
ALTER TABLE policy.policy_exception ADD CONSTRAINT policy_exception_exception_state_chk CHECK (exception_state IN ('open'));
ALTER TABLE revenue_assurance.leakage_case ADD CONSTRAINT leakage_case_leakage_type_chk CHECK (leakage_type IN ('missing_usage_charge'));
ALTER TABLE revenue_assurance.leakage_case ADD CONSTRAINT leakage_case_case_status_chk CHECK (case_status IN ('open'));
ALTER TABLE revenue_assurance.leakage_case ADD CONSTRAINT leakage_case_severity_chk CHECK (severity IN ('low', 'medium', 'high'));
ALTER TABLE revenue_assurance.leakage_case ADD CONSTRAINT leakage_case_expected_amount_chk CHECK (expected_amount BETWEEN 0 AND 1000000);
ALTER TABLE revenue_assurance.leakage_case ADD CONSTRAINT leakage_case_billed_amount_chk CHECK (billed_amount BETWEEN 0 AND 1000000);
ALTER TABLE revenue_assurance.leakage_case ADD CONSTRAINT leakage_case_leakage_amount_chk CHECK (leakage_amount BETWEEN 0 AND 1000000);
ALTER TABLE service.service_degradation_event ADD CONSTRAINT service_degradation_event_event_type_chk CHECK (event_type IN ('measured_threshold', 'service_problem'));
ALTER TABLE service.service_degradation_event ADD CONSTRAINT service_degradation_event_impact_level_chk CHECK (impact_level IN ('critical', 'major', 'minor'));
ALTER TABLE service.service_dependency ADD CONSTRAINT service_dependency_dependency_type_chk CHECK (dependency_type IN ('required_for_delivery'));
ALTER TABLE service.service_hierarchy ADD CONSTRAINT service_hierarchy_hierarchy_type_chk CHECK (hierarchy_type IN ('realization'));
ALTER TABLE service.service_hierarchy ADD CONSTRAINT service_hierarchy_hierarchy_depth_chk CHECK (hierarchy_depth BETWEEN 1 AND 100);
ALTER TABLE usage.data_session ADD CONSTRAINT data_session_total_volume_mb_chk CHECK (total_volume_mb BETWEEN 0 AND 1000000);
ALTER TABLE usage.message_detail ADD CONSTRAINT message_detail_message_type_chk CHECK (message_type IN ('sms', 'mms'));
ALTER TABLE usage.message_detail ADD CONSTRAINT message_detail_message_count_chk CHECK (message_count BETWEEN 1 AND 2);
ALTER TABLE usage.roaming_event ADD CONSTRAINT roaming_event_event_type_chk CHECK (event_type IN ('voice', 'sms', 'data'));
ALTER TABLE usage.roaming_event ADD CONSTRAINT roaming_event_wholesale_charge_chk CHECK (wholesale_charge BETWEEN 0 AND 100000);
ALTER TABLE usage.voice_call_detail ADD CONSTRAINT voice_call_detail_duration_seconds_chk CHECK (duration_seconds BETWEEN 0 AND 86400);
ALTER TABLE agentic.agent_task ADD CONSTRAINT agent_task_task_type_chk CHECK (task_type IN ('assess_incident'));
ALTER TABLE agentic.agent_task ADD CONSTRAINT agent_task_task_state_chk CHECK (task_state IN ('completed'));
ALTER TABLE ai.prediction ADD CONSTRAINT prediction_metric_name_chk CHECK (metric_name IN ('utilization_pct'));
ALTER TABLE ai.prediction ADD CONSTRAINT prediction_predicted_value_chk CHECK (predicted_value BETWEEN 0 AND 100);
ALTER TABLE ai.prediction ADD CONSTRAINT prediction_confidence_chk CHECK (confidence BETWEEN 0 AND 1);
ALTER TABLE automation.closed_loop ADD CONSTRAINT closed_loop_loop_state_chk CHECK (loop_state IN ('closed', 'escalated'));
ALTER TABLE automation.decision_record ADD CONSTRAINT decision_record_decision_chk CHECK (decision IN ('permit'));
ALTER TABLE billing.account_credit_event ADD CONSTRAINT account_credit_event_event_type_chk CHECK (event_type IN ('credit', 'allocation', 'release', 'reversal'));
ALTER TABLE billing.account_credit_event ADD CONSTRAINT account_credit_event_amount_chk CHECK (amount BETWEEN -10000000 AND 10000000);
ALTER TABLE commercial.sla_violation ADD CONSTRAINT sla_violation_one_sla_evidence_chk CHECK ((service_quality_measurement_id is not null and network_incident_impact_id is null) or (service_quality_measurement_id is null and network_incident_impact_id is not null));
ALTER TABLE commercial.sla_violation ADD CONSTRAINT sla_violation_credit_amount_chk CHECK (credit_amount BETWEEN 0 AND 10000000);
ALTER TABLE commercial.sla_violation ADD CONSTRAINT sla_violation_evidence_type_chk CHECK (evidence_type IN ('service_quality_measurement', 'incident_repair'));
ALTER TABLE commercial.sla_violation ADD CONSTRAINT sla_violation_credit_status_chk CHECK (credit_status IN ('accrued', 'unpriced'));
ALTER TABLE commercial.sla_violation ADD CONSTRAINT sla_violation_posting_status_chk CHECK (posting_status IN ('unposted', 'posted'));
ALTER TABLE knowledge.knowledge_evidence ADD CONSTRAINT knowledge_evidence_evidence_type_chk CHECK (evidence_type IN ('runbook_citation'));
ALTER TABLE knowledge.knowledge_evidence ADD CONSTRAINT knowledge_evidence_relevance_score_chk CHECK (relevance_score BETWEEN 0 AND 1);
ALTER TABLE operations.appointment ADD CONSTRAINT appointment_appointment_status_chk CHECK (appointment_status IN ('initialized', 'confirmed', 'cancelled', 'completed', 'failed'));
ALTER TABLE operations.lifecycle_observation ADD CONSTRAINT lifecycle_observation_delivery_sequence_chk CHECK (delivery_sequence BETWEEN 1 AND 2);
ALTER TABLE agentic.agent_decision ADD CONSTRAINT agent_decision_decision_type_chk CHECK (decision_type IN ('permit', 'recommend', 'deny'));
ALTER TABLE agentic.agent_handover ADD CONSTRAINT agent_handover_handover_reason_chk CHECK (handover_reason IN ('action_failed'));
ALTER TABLE agentic.agent_handover ADD CONSTRAINT agent_handover_handover_state_chk CHECK (handover_state IN ('accepted'));
ALTER TABLE agentic.agent_interaction ADD CONSTRAINT agent_interaction_interaction_type_chk CHECK (interaction_type IN ('tool_request', 'tool_response'));
ALTER TABLE agentic.agent_interaction ADD CONSTRAINT agent_interaction_tool_name_chk CHECK (tool_name IN ('network_evidence_lookup'));
ALTER TABLE agentic.agent_interaction ADD CONSTRAINT agent_interaction_interaction_state_chk CHECK (interaction_state IN ('completed'));
ALTER TABLE agentic.agent_memory ADD CONSTRAINT agent_memory_memory_type_chk CHECK (memory_type IN ('retrieved_runbook'));
ALTER TABLE operations.field_visit ADD CONSTRAINT field_visit_visit_type_chk CHECK (visit_type IN ('install', 'repair', 'disconnect', 'equipment_swap', 'site_maintenance'));
ALTER TABLE operations.field_visit ADD CONSTRAINT field_visit_visit_outcome_chk CHECK (visit_outcome IN ('completed', 'repeat_required', 'no_access', 'parts_missing', 'incomplete'));
ALTER TABLE operations.field_visit ADD CONSTRAINT field_visit_labor_minutes_chk CHECK (labor_minutes BETWEEN 0 AND 1440);
ALTER TABLE operations.field_visit ADD CONSTRAINT field_visit_dispatch_cost_chk CHECK (dispatch_cost BETWEEN 0 AND 100000);
ALTER TABLE operations.field_visit ADD CONSTRAINT field_visit_labor_cost_chk CHECK (labor_cost BETWEEN 0 AND 100000);
