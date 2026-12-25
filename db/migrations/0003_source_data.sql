CREATE TABLE src_payments (
    row_no int NOT NULL,
    payment_id text, vendor_id text, invoice_no text, invoice_date text, pay_date text,
    amount text, agency text, po_id text, cardholder_id text
);
CREATE UNIQUE INDEX src_payments_payment_id ON src_payments (payment_id);
CREATE INDEX src_payments_vendor_id ON src_payments (vendor_id);
CREATE INDEX src_payments_invoice_no ON src_payments (invoice_no);

CREATE TABLE src_vendors (
    row_no int NOT NULL,
    vendor_id text, name text, tin text, address text, bank_account text, phone text
);
CREATE UNIQUE INDEX src_vendors_vendor_id ON src_vendors (vendor_id);

CREATE TABLE src_employees (
    row_no int NOT NULL,
    employee_id text, name text, address text, bank_account text, phone text
);
CREATE UNIQUE INDEX src_employees_employee_id ON src_employees (employee_id);

CREATE TABLE src_exclusions (
    row_no int NOT NULL,
    source text, name text, tin text, excluded_on text
);

CREATE TABLE src_manifest (
    id int PRIMARY KEY CHECK (id = 1),
    manifest jsonb NOT NULL
);
