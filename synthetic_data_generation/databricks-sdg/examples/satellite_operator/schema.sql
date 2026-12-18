-- A satellite broadband provider serving rural homes, farms and remote businesses.

CREATE TABLE core.client (
  client_ref          VARCHAR(14)   PRIMARY KEY,
  display_name        VARCHAR(100)  NOT NULL,
  client_class        VARCHAR(12)   NOT NULL CHECK (client_class IN ('residential', 'farm', 'business', 'government')),
  country_code        CHAR(2)       NOT NULL,
  first_contract_at   TIMESTAMP     NOT NULL,
  closed_on           DATE
);

CREATE TABLE core.client_location (
  location_ref        VARCHAR(16)   PRIMARY KEY,
  client_ref          VARCHAR(14)   NOT NULL REFERENCES core.client(client_ref),
  latitude            DOUBLE        NOT NULL,
  longitude           DOUBLE        NOT NULL,
  terrain             VARCHAR(10)   NOT NULL CHECK (terrain IN ('plains', 'hills', 'mountains', 'coastal'))
);

CREATE TABLE network.gateway (
  gateway_code        VARCHAR(8)    PRIMARY KEY,
  country_code        CHAR(2)       NOT NULL,
  built_year          INT           NOT NULL
);

CREATE TABLE network.beam (
  beam_code           VARCHAR(10)   PRIMARY KEY,
  gateway_code        VARCHAR(8)    NOT NULL REFERENCES network.gateway(gateway_code),
  capacity_gbps       DOUBLE        NOT NULL CHECK (capacity_gbps > 0),
  band                VARCHAR(4)    NOT NULL CHECK (band IN ('Ka', 'Ku'))
) COMMENT 'A satellite spot beam; terminals in its footprint share its capacity';

CREATE TABLE plans.service_plan (
  plan_code           VARCHAR(10)   PRIMARY KEY,
  plan_label          VARCHAR(60)   NOT NULL,
  monthly_fee         DECIMAL(9,2)  NOT NULL CHECK (monthly_fee >= 0),
  priority_data_gb    INT           NOT NULL CHECK (priority_data_gb IN (50, 100, 200, 500, 1000)),
  download_mbps       INT           NOT NULL,
  for_business        BOOLEAN       NOT NULL,
  sold_from           DATE          NOT NULL,
  sold_until          DATE
);

CREATE TABLE services.terminal_service (
  service_ref         VARCHAR(18)   PRIMARY KEY,
  client_ref          VARCHAR(14)   NOT NULL REFERENCES core.client(client_ref),
  location_ref        VARCHAR(16)   NOT NULL REFERENCES core.client_location(location_ref),
  plan_code           VARCHAR(10)   NOT NULL REFERENCES plans.service_plan(plan_code),
  beam_code           VARCHAR(10)   NOT NULL REFERENCES network.beam(beam_code),
  terminal_serial     VARCHAR(20)   NOT NULL,
  went_live_at        TIMESTAMP     NOT NULL,
  disconnected_at     TIMESTAMP,
  service_status      VARCHAR(12)   NOT NULL CHECK (service_status IN ('live', 'paused', 'disconnected'))
);

CREATE TABLE services.data_usage_daily (
  service_ref         VARCHAR(18)   NOT NULL REFERENCES services.terminal_service(service_ref),
  usage_day           DATE          NOT NULL,
  priority_gb         DOUBLE        NOT NULL CHECK (priority_gb >= 0),
  standard_gb         DOUBLE        NOT NULL CHECK (standard_gb >= 0),
  PRIMARY KEY (service_ref, usage_day)
);

CREATE TABLE network.beam_degradation (
  degradation_ref     VARCHAR(16)   PRIMARY KEY,
  beam_code           VARCHAR(10)   NOT NULL REFERENCES network.beam(beam_code),
  cause               VARCHAR(16)   NOT NULL CHECK (cause IN ('rain_fade', 'congestion', 'gateway_fault', 'maintenance')),
  began_at            TIMESTAMP     NOT NULL,
  ended_at            TIMESTAMP
);

CREATE TABLE field.install_job (
  job_ref             VARCHAR(16)   PRIMARY KEY,
  service_ref         VARCHAR(18)   NOT NULL REFERENCES services.terminal_service(service_ref),
  installer_company   VARCHAR(40)   NOT NULL,
  booked_for          DATE          NOT NULL,
  attended_at         TIMESTAMP,
  job_result          VARCHAR(16)   CHECK (job_result IN ('installed', 'no_line_of_sight', 'customer_absent', 'rebooked'))
);

CREATE TABLE support.case_record (
  case_ref            VARCHAR(16)   PRIMARY KEY,
  client_ref          VARCHAR(14)   NOT NULL REFERENCES core.client(client_ref),
  service_ref         VARCHAR(18)   REFERENCES services.terminal_service(service_ref),
  topic               VARCHAR(20)   NOT NULL CHECK (topic IN ('slow_speed', 'no_connection', 'billing', 'data_cap', 'relocation', 'cancel_request')),
  logged_at           TIMESTAMP     NOT NULL,
  closed_at           TIMESTAMP,
  case_status         VARCHAR(10)   NOT NULL CHECK (case_status IN ('open', 'pending', 'solved'))
);

CREATE TABLE finance.charge_statement (
  statement_ref       VARCHAR(18)   PRIMARY KEY,
  client_ref          VARCHAR(14)   NOT NULL REFERENCES core.client(client_ref),
  cycle_start         DATE          NOT NULL,
  cycle_end           DATE          NOT NULL,
  produced_on         DATE          NOT NULL,
  pay_by              DATE          NOT NULL,
  amount_total        DECIMAL(10,2) NOT NULL
);

CREATE TABLE finance.statement_entry (
  entry_ref           VARCHAR(22)   PRIMARY KEY,
  statement_ref       VARCHAR(18)   NOT NULL REFERENCES finance.charge_statement(statement_ref),
  service_ref         VARCHAR(18)   REFERENCES services.terminal_service(service_ref),
  entry_type          VARCHAR(16)   NOT NULL CHECK (entry_type IN ('plan_fee', 'data_top_up', 'equipment_rental', 'install_fee', 'credit', 'vat')),
  amount              DECIMAL(10,2) NOT NULL
);

CREATE TABLE finance.settlement (
  settlement_ref      VARCHAR(18)   PRIMARY KEY,
  statement_ref       VARCHAR(18)   NOT NULL REFERENCES finance.charge_statement(statement_ref),
  settled_at          TIMESTAMP     NOT NULL,
  amount              DECIMAL(10,2) NOT NULL CHECK (amount > 0),
  channel             VARCHAR(12)   NOT NULL CHECK (channel IN ('card', 'direct_debit', 'bank', 'cash_agent'))
);
