-- A mobile operator's core data model, written the way a customer might hand it over.
-- No NOT NULL constraints, on purpose: hand-written DDL often lacks them.

CREATE TABLE crm.subscriber (
  subscriber_id     VARCHAR(20)  PRIMARY KEY,
  first_name        VARCHAR(60)  NOT NULL,
  last_name         VARCHAR(60)  NOT NULL,
  email             VARCHAR(120),
  date_of_birth     DATE,
  segment           VARCHAR(20)  NOT NULL CHECK (segment IN ('consumer', 'small_business', 'enterprise')),
  home_region       VARCHAR(20)  NOT NULL,
  created_at        TIMESTAMP    NOT NULL,
  status            VARCHAR(20)  NOT NULL CHECK (status IN ('active', 'suspended', 'closed'))
) COMMENT 'One row per person or business holding an account';

CREATE TABLE product.tariff_plan (
  plan_id           VARCHAR(20)  PRIMARY KEY,
  plan_name         VARCHAR(80)  NOT NULL,
  plan_type         VARCHAR(20)  NOT NULL CHECK (plan_type IN ('prepaid', 'postpaid')),
  monthly_fee       DECIMAL(10,2) NOT NULL CHECK (monthly_fee >= 0),
  data_allowance_gb DOUBLE,
  launched_date     DATE         NOT NULL,
  retired_date      DATE
);

CREATE TABLE product.subscription (
  subscription_id   VARCHAR(24)  PRIMARY KEY,
  subscriber_id     VARCHAR(20)  NOT NULL REFERENCES crm.subscriber(subscriber_id),
  plan_id           VARCHAR(20)  NOT NULL REFERENCES product.tariff_plan(plan_id),
  msisdn            VARCHAR(15)  NOT NULL,
  activated_at      TIMESTAMP    NOT NULL,
  terminated_at     TIMESTAMP,
  status            VARCHAR(20)  NOT NULL CHECK (status IN ('active', 'suspended', 'terminated'))
);

CREATE TABLE network.sim_card (
  iccid             VARCHAR(22)  PRIMARY KEY,
  subscription_id   VARCHAR(24)  REFERENCES product.subscription(subscription_id),
  imsi              VARCHAR(15)  NOT NULL,
  issued_at         TIMESTAMP    NOT NULL,
  sim_type          VARCHAR(10)  NOT NULL CHECK (sim_type IN ('physical', 'esim'))
);

CREATE TABLE network.cell_site (
  cell_id           VARCHAR(16)  PRIMARY KEY,
  region            VARCHAR(20)  NOT NULL,
  technology        VARCHAR(8)   NOT NULL CHECK (technology IN ('4G', '5G')),
  latitude          DOUBLE       NOT NULL,
  longitude         DOUBLE       NOT NULL,
  commissioned_date DATE         NOT NULL
);

CREATE TABLE usage.usage_event (
  usage_event_id    VARCHAR(32)  PRIMARY KEY,
  subscription_id   VARCHAR(24)  NOT NULL REFERENCES product.subscription(subscription_id),
  cell_id           VARCHAR(16)  REFERENCES network.cell_site(cell_id),
  event_type        VARCHAR(10)  NOT NULL CHECK (event_type IN ('voice', 'sms', 'data')),
  started_at        TIMESTAMP    NOT NULL,
  duration_seconds  INT          CHECK (duration_seconds >= 0),
  data_mb           DOUBLE       CHECK (data_mb >= 0),
  roaming           BOOLEAN      NOT NULL
);

CREATE TABLE billing.bill (
  bill_id           VARCHAR(24)  PRIMARY KEY,
  subscriber_id     VARCHAR(20)  NOT NULL REFERENCES crm.subscriber(subscriber_id),
  period_start      DATE         NOT NULL,
  period_end        DATE         NOT NULL,
  issued_date       DATE         NOT NULL,
  due_date          DATE         NOT NULL,
  total_amount      DECIMAL(12,2) NOT NULL CHECK (total_amount >= 0)
);

CREATE TABLE billing.bill_line (
  bill_line_id      VARCHAR(30)  PRIMARY KEY,
  bill_id           VARCHAR(24)  NOT NULL REFERENCES billing.bill(bill_id),
  subscription_id   VARCHAR(24)  REFERENCES product.subscription(subscription_id),
  line_type         VARCHAR(20)  NOT NULL CHECK (line_type IN ('recurring', 'usage', 'roaming', 'discount', 'tax')),
  line_amount       DECIMAL(12,2) NOT NULL
);

CREATE TABLE billing.payment (
  payment_id        VARCHAR(24)  PRIMARY KEY,
  bill_id           VARCHAR(24)  NOT NULL REFERENCES billing.bill(bill_id),
  paid_at           TIMESTAMP    NOT NULL,
  paid_amount       DECIMAL(12,2) NOT NULL CHECK (paid_amount > 0),
  method            VARCHAR(20)  NOT NULL CHECK (method IN ('direct_debit', 'card', 'bank_transfer', 'voucher'))
);

CREATE TABLE care.support_ticket (
  ticket_id         VARCHAR(24)  PRIMARY KEY,
  subscriber_id     VARCHAR(20)  NOT NULL REFERENCES crm.subscriber(subscriber_id),
  subscription_id   VARCHAR(24)  REFERENCES product.subscription(subscription_id),
  opened_at         TIMESTAMP    NOT NULL,
  resolved_at       TIMESTAMP,
  category          VARCHAR(30)  NOT NULL CHECK (category IN ('billing', 'coverage', 'device', 'plan_change', 'other')),
  channel           VARCHAR(20)  NOT NULL CHECK (channel IN ('call_center', 'app', 'store', 'chat'))
);
