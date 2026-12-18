-- Core data model of a regional fibre-to-the-home operator.

CREATE TABLE network.fibre_cabinet (
  cabinet_id          VARCHAR(12)   PRIMARY KEY,
  region              VARCHAR(30)   NOT NULL,
  olt_name            VARCHAR(30)   NOT NULL,
  capacity_ports      INT           NOT NULL CHECK (capacity_ports > 0),
  commissioned_date   DATE          NOT NULL
);

CREATE TABLE crm.premises (
  premises_id         VARCHAR(14)   PRIMARY KEY,
  cabinet_id          VARCHAR(12)   NOT NULL REFERENCES network.fibre_cabinet(cabinet_id),
  address_line        VARCHAR(120)  NOT NULL,
  postcode            VARCHAR(10)   NOT NULL,
  dwelling_type       VARCHAR(20)   NOT NULL CHECK (dwelling_type IN ('house', 'apartment', 'business_unit')),
  serviceable_since   DATE          NOT NULL
);

CREATE TABLE crm.household (
  household_id        VARCHAR(14)   PRIMARY KEY,
  premises_id         VARCHAR(14)   NOT NULL REFERENCES crm.premises(premises_id),
  account_name        VARCHAR(100)  NOT NULL,
  customer_type       VARCHAR(20)   NOT NULL CHECK (customer_type IN ('residential', 'small_business')),
  email               VARCHAR(120),
  phone               VARCHAR(20),
  created_at          TIMESTAMP     NOT NULL,
  closed_at           TIMESTAMP,
  status              VARCHAR(20)   NOT NULL CHECK (status IN ('active', 'suspended', 'closed'))
);

CREATE TABLE product.broadband_plan (
  plan_id             VARCHAR(12)   PRIMARY KEY,
  plan_name           VARCHAR(60)   NOT NULL,
  download_mbps       INT           NOT NULL,
  upload_mbps         INT           NOT NULL,
  monthly_price       DECIMAL(10,2) NOT NULL CHECK (monthly_price >= 0),
  contract_months     INT           NOT NULL CHECK (contract_months IN (1, 12, 18, 24)),
  launched_date       DATE          NOT NULL,
  retired_date        DATE
);

CREATE TABLE product.service (
  service_id          VARCHAR(16)   PRIMARY KEY,
  household_id        VARCHAR(14)   NOT NULL REFERENCES crm.household(household_id),
  plan_id             VARCHAR(12)   REFERENCES product.broadband_plan(plan_id),
  service_type        VARCHAR(12)   NOT NULL CHECK (service_type IN ('broadband', 'tv', 'home_phone')),
  activated_at        TIMESTAMP     NOT NULL,
  cancelled_at        TIMESTAMP,
  cancel_reason       VARCHAR(30),
  status              VARCHAR(20)   NOT NULL CHECK (status IN ('active', 'suspended', 'cancelled'))
);

CREATE TABLE network.cpe_device (
  device_id           VARCHAR(16)   PRIMARY KEY,
  service_id          VARCHAR(16)   NOT NULL REFERENCES product.service(service_id),
  device_type         VARCHAR(16)   NOT NULL CHECK (device_type IN ('ont', 'router', 'set_top_box')),
  model               VARCHAR(40)   NOT NULL,
  installed_at        TIMESTAMP     NOT NULL,
  returned_at         TIMESTAMP
) COMMENT 'Customer premises equipment assigned to a service';

CREATE TABLE field.technician (
  technician_id       VARCHAR(10)   PRIMARY KEY,
  region              VARCHAR(30)   NOT NULL,
  employment          VARCHAR(12)   NOT NULL CHECK (employment IN ('employee', 'contractor')),
  hired_date          DATE          NOT NULL
);

CREATE TABLE field.install_order (
  order_id            VARCHAR(16)   PRIMARY KEY,
  household_id        VARCHAR(14)   NOT NULL REFERENCES crm.household(household_id),
  service_id          VARCHAR(16)   NOT NULL REFERENCES product.service(service_id),
  install_type        VARCHAR(16)   NOT NULL CHECK (install_type IN ('self_install', 'technician')),
  ordered_at          TIMESTAMP     NOT NULL,
  scheduled_date      DATE          NOT NULL,
  completed_at        TIMESTAMP,
  status              VARCHAR(12)   NOT NULL CHECK (status IN ('scheduled', 'completed', 'cancelled', 'failed'))
);

CREATE TABLE care.ticket (
  ticket_id           VARCHAR(16)   PRIMARY KEY,
  household_id        VARCHAR(14)   NOT NULL REFERENCES crm.household(household_id),
  service_id          VARCHAR(16)   REFERENCES product.service(service_id),
  category            VARCHAR(20)   NOT NULL CHECK (category IN ('no_service', 'slow_speed', 'billing', 'moving_home', 'cancellation', 'equipment')),
  channel             VARCHAR(10)   NOT NULL CHECK (channel IN ('phone', 'chat', 'app')),
  opened_at           TIMESTAMP     NOT NULL,
  resolved_at         TIMESTAMP,
  status              VARCHAR(12)   NOT NULL CHECK (status IN ('open', 'resolved', 'closed'))
);

CREATE TABLE field.field_visit (
  visit_id            VARCHAR(16)   PRIMARY KEY,
  technician_id       VARCHAR(10)   NOT NULL REFERENCES field.technician(technician_id),
  order_id            VARCHAR(16)   REFERENCES field.install_order(order_id),
  ticket_id           VARCHAR(16)   REFERENCES care.ticket(ticket_id),
  visit_type          VARCHAR(12)   NOT NULL CHECK (visit_type IN ('install', 'repair', 'recovery')),
  arrived_at          TIMESTAMP     NOT NULL,
  finished_at         TIMESTAMP,
  outcome             VARCHAR(16)   CHECK (outcome IN ('resolved', 'revisit_needed', 'no_access'))
) COMMENT 'A technician visit to a premises, for an install order or a fault ticket';

CREATE TABLE network.outage (
  outage_id           VARCHAR(14)   PRIMARY KEY,
  cabinet_id          VARCHAR(12)   NOT NULL REFERENCES network.fibre_cabinet(cabinet_id),
  started_at          TIMESTAMP     NOT NULL,
  restored_at         TIMESTAMP,
  cause               VARCHAR(20)   NOT NULL CHECK (cause IN ('fibre_cut', 'power', 'equipment', 'planned_maintenance'))
);

CREATE TABLE usage.daily_usage (
  service_id          VARCHAR(16)   NOT NULL REFERENCES product.service(service_id),
  usage_date          DATE          NOT NULL,
  download_gb         DOUBLE        NOT NULL CHECK (download_gb >= 0),
  upload_gb           DOUBLE        NOT NULL CHECK (upload_gb >= 0),
  peak_mbps           DOUBLE,
  PRIMARY KEY (service_id, usage_date)
) COMMENT 'Traffic per broadband service per day';

CREATE TABLE billing.invoice (
  invoice_id          VARCHAR(16)   PRIMARY KEY,
  household_id        VARCHAR(14)   NOT NULL REFERENCES crm.household(household_id),
  period_start        DATE          NOT NULL,
  period_end          DATE          NOT NULL,
  issued_date         DATE          NOT NULL,
  due_date            DATE          NOT NULL,
  total_amount        DECIMAL(10,2) NOT NULL,
  status              VARCHAR(12)   NOT NULL CHECK (status IN ('issued', 'paid', 'overdue', 'written_off'))
);

CREATE TABLE billing.invoice_line (
  line_id             VARCHAR(20)   PRIMARY KEY,
  invoice_id          VARCHAR(16)   NOT NULL REFERENCES billing.invoice(invoice_id),
  service_id          VARCHAR(16)   REFERENCES product.service(service_id),
  line_type           VARCHAR(16)   NOT NULL CHECK (line_type IN ('recurring', 'install_fee', 'equipment', 'credit', 'tax')),
  amount              DECIMAL(10,2) NOT NULL
);

CREATE TABLE billing.payment (
  payment_id          VARCHAR(16)   PRIMARY KEY,
  invoice_id          VARCHAR(16)   NOT NULL REFERENCES billing.invoice(invoice_id),
  paid_at             TIMESTAMP     NOT NULL,
  amount              DECIMAL(10,2) NOT NULL CHECK (amount > 0),
  method              VARCHAR(16)   NOT NULL CHECK (method IN ('direct_debit', 'card', 'bank_transfer'))
);
