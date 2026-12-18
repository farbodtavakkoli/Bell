-- A convergent operator (mobile, fixed broadband, business connectivity) modelled loosely on
-- TM Forum SID entities. Names follow SID; this is not a drop-in SID model.

CREATE TABLE party.party (
  party_id              VARCHAR(20)   PRIMARY KEY,
  party_type            VARCHAR(16)   NOT NULL CHECK (party_type IN ('individual', 'organization')),
  name                  VARCHAR(120)  NOT NULL,
  email                 VARCHAR(120),
  created_at            TIMESTAMP     NOT NULL
);

CREATE TABLE party.geographic_address (
  address_id            VARCHAR(20)   PRIMARY KEY,
  street                VARCHAR(120)  NOT NULL,
  city                  VARCHAR(60)   NOT NULL,
  postcode              VARCHAR(12)   NOT NULL,
  region                VARCHAR(30)   NOT NULL
);

CREATE TABLE customer.customer (
  customer_id           VARCHAR(20)   PRIMARY KEY,
  party_id              VARCHAR(20)   NOT NULL REFERENCES party.party(party_id),
  segment               VARCHAR(20)   NOT NULL CHECK (segment IN ('consumer', 'small_business', 'enterprise')),
  status                VARCHAR(16)   NOT NULL CHECK (status IN ('active', 'suspended', 'terminated')),
  valid_from            TIMESTAMP     NOT NULL,
  valid_to              TIMESTAMP
);

CREATE TABLE customer.customer_account (
  account_id            VARCHAR(20)   PRIMARY KEY,
  customer_id           VARCHAR(20)   NOT NULL REFERENCES customer.customer(customer_id),
  billing_address_id    VARCHAR(20)   REFERENCES party.geographic_address(address_id),
  bill_cycle_day        INT           NOT NULL CHECK (bill_cycle_day BETWEEN 1 AND 28),
  payment_method        VARCHAR(16)   NOT NULL CHECK (payment_method IN ('direct_debit', 'card', 'invoice')),
  opened_at             TIMESTAMP     NOT NULL,
  closed_at             TIMESTAMP
);

CREATE TABLE product.product_offering (
  offering_id           VARCHAR(16)   PRIMARY KEY,
  name                  VARCHAR(80)   NOT NULL,
  product_line          VARCHAR(20)   NOT NULL CHECK (product_line IN ('mobile', 'broadband', 'business_connectivity', 'tv')),
  is_bundle             BOOLEAN       NOT NULL,
  valid_from            DATE          NOT NULL,
  valid_to              DATE
);

CREATE TABLE product.product_offering_price (
  price_id              VARCHAR(16)   PRIMARY KEY,
  offering_id           VARCHAR(16)   NOT NULL REFERENCES product.product_offering(offering_id),
  price_type            VARCHAR(12)   NOT NULL CHECK (price_type IN ('recurring', 'one_time', 'usage')),
  amount                DECIMAL(10,2) NOT NULL CHECK (amount >= 0),
  valid_from            DATE          NOT NULL,
  valid_to              DATE
);

CREATE TABLE product.product (
  product_id            VARCHAR(20)   PRIMARY KEY,
  account_id            VARCHAR(20)   NOT NULL REFERENCES customer.customer_account(account_id),
  offering_id           VARCHAR(16)   NOT NULL REFERENCES product.product_offering(offering_id),
  install_address_id    VARCHAR(20)   REFERENCES party.geographic_address(address_id),
  status                VARCHAR(16)   NOT NULL CHECK (status IN ('pending', 'active', 'suspended', 'terminated')),
  start_date            TIMESTAMP     NOT NULL,
  termination_date      TIMESTAMP
) COMMENT 'Product inventory: what each account holds';

CREATE TABLE resource.resource (
  resource_id           VARCHAR(20)   PRIMARY KEY,
  resource_type         VARCHAR(20)   NOT NULL CHECK (resource_type IN ('cell_site', 'access_node', 'core_router')),
  region                VARCHAR(30)   NOT NULL,
  operational_state     VARCHAR(12)   NOT NULL CHECK (operational_state IN ('enabled', 'disabled')),
  commissioned_date     DATE          NOT NULL
) COMMENT 'Network resources that services run on';

CREATE TABLE service.service (
  service_id            VARCHAR(20)   PRIMARY KEY,
  product_id            VARCHAR(20)   NOT NULL REFERENCES product.product(product_id),
  resource_id           VARCHAR(20)   REFERENCES resource.resource(resource_id),
  service_type          VARCHAR(20)   NOT NULL CHECK (service_type IN ('mobile_voice_data', 'fixed_access', 'ethernet', 'iptv')),
  state                 VARCHAR(12)   NOT NULL CHECK (state IN ('designed', 'active', 'inactive', 'terminated')),
  activated_at          TIMESTAMP     NOT NULL,
  deactivated_at        TIMESTAMP
) COMMENT 'Customer-facing service instance';

CREATE TABLE product.product_order (
  order_id              VARCHAR(20)   PRIMARY KEY,
  account_id            VARCHAR(20)   NOT NULL REFERENCES customer.customer_account(account_id),
  product_id            VARCHAR(20)   REFERENCES product.product(product_id),
  order_type            VARCHAR(12)   NOT NULL CHECK (order_type IN ('add', 'modify', 'delete')),
  channel               VARCHAR(12)   NOT NULL CHECK (channel IN ('web', 'retail', 'call_center', 'partner')),
  state                 VARCHAR(16)   NOT NULL CHECK (state IN ('acknowledged', 'in_progress', 'completed', 'failed', 'cancelled')),
  order_date            TIMESTAMP     NOT NULL,
  completion_date       TIMESTAMP
);

CREATE TABLE resource.service_problem (
  problem_id            VARCHAR(20)   PRIMARY KEY,
  resource_id           VARCHAR(20)   NOT NULL REFERENCES resource.resource(resource_id),
  impact                VARCHAR(12)   NOT NULL CHECK (impact IN ('degraded', 'outage')),
  raised_at             TIMESTAMP     NOT NULL,
  cleared_at            TIMESTAMP
) COMMENT 'Network problems affecting the services on a resource';

CREATE TABLE assurance.trouble_ticket (
  ticket_id             VARCHAR(20)   PRIMARY KEY,
  customer_id           VARCHAR(20)   NOT NULL REFERENCES customer.customer(customer_id),
  service_id            VARCHAR(20)   REFERENCES service.service(service_id),
  ticket_type           VARCHAR(16)   NOT NULL CHECK (ticket_type IN ('fault', 'billing', 'information', 'complaint')),
  severity              VARCHAR(8)    NOT NULL CHECK (severity IN ('minor', 'major', 'critical')),
  channel               VARCHAR(12)   NOT NULL CHECK (channel IN ('phone', 'chat', 'email', 'app')),
  status                VARCHAR(12)   NOT NULL CHECK (status IN ('acknowledged', 'in_progress', 'resolved', 'closed')),
  creation_date         TIMESTAMP     NOT NULL,
  resolution_date       TIMESTAMP
);

CREATE TABLE workforce.work_order (
  work_order_id         VARCHAR(20)   PRIMARY KEY,
  order_id              VARCHAR(20)   REFERENCES product.product_order(order_id),
  ticket_id             VARCHAR(20)   REFERENCES assurance.trouble_ticket(ticket_id),
  address_id            VARCHAR(20)   NOT NULL REFERENCES party.geographic_address(address_id),
  work_type             VARCHAR(12)   NOT NULL CHECK (work_type IN ('install', 'repair', 'survey')),
  state                 VARCHAR(12)   NOT NULL CHECK (state IN ('scheduled', 'completed', 'cancelled')),
  scheduled_start       TIMESTAMP     NOT NULL,
  completed_at          TIMESTAMP
) COMMENT 'Field work for an order or a trouble ticket';

CREATE TABLE usage.usage (
  usage_id              VARCHAR(32)   PRIMARY KEY,
  service_id            VARCHAR(20)   NOT NULL REFERENCES service.service(service_id),
  usage_type            VARCHAR(8)    NOT NULL CHECK (usage_type IN ('voice', 'sms', 'data')),
  usage_date            TIMESTAMP     NOT NULL,
  quantity              DOUBLE        NOT NULL CHECK (quantity >= 0),
  unit                  VARCHAR(8)    NOT NULL CHECK (unit IN ('seconds', 'messages', 'mb'))
);

CREATE TABLE billing.customer_bill (
  bill_id               VARCHAR(20)   PRIMARY KEY,
  account_id            VARCHAR(20)   NOT NULL REFERENCES customer.customer_account(account_id),
  bill_date             DATE          NOT NULL,
  period_start          DATE          NOT NULL,
  period_end            DATE          NOT NULL,
  payment_due_date      DATE          NOT NULL,
  amount_due            DECIMAL(12,2) NOT NULL,
  state                 VARCHAR(12)   NOT NULL CHECK (state IN ('new', 'sent', 'settled', 'partially_paid', 'overdue'))
);

CREATE TABLE billing.applied_billing_rate (
  rate_id               VARCHAR(24)   PRIMARY KEY,
  bill_id               VARCHAR(20)   NOT NULL REFERENCES billing.customer_bill(bill_id),
  product_id            VARCHAR(20)   REFERENCES product.product(product_id),
  rate_type             VARCHAR(12)   NOT NULL CHECK (rate_type IN ('recurring', 'usage', 'one_time', 'discount', 'tax')),
  amount                DECIMAL(12,2) NOT NULL
) COMMENT 'Applied customer billing rates: the lines of a bill';

CREATE TABLE billing.payment (
  payment_id            VARCHAR(20)   PRIMARY KEY,
  account_id            VARCHAR(20)   NOT NULL REFERENCES customer.customer_account(account_id),
  bill_id               VARCHAR(20)   REFERENCES billing.customer_bill(bill_id),
  payment_date          TIMESTAMP     NOT NULL,
  amount                DECIMAL(12,2) NOT NULL CHECK (amount > 0),
  payment_method        VARCHAR(16)   NOT NULL CHECK (payment_method IN ('direct_debit', 'card', 'bank_transfer'))
);
