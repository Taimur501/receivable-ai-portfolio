-- All eight tables contain only the latest verified synthetic snapshot.
-- Amounts and credit limits are integer EUR cents. Dates use YYYY-MM-DD.
BEGIN IMMEDIATE;

CREATE TABLE customers (
    customer_id TEXT PRIMARY KEY,
    customer_name TEXT NOT NULL,
    country TEXT NOT NULL,
    city TEXT NOT NULL,
    industry TEXT NOT NULL,
    customer_segment TEXT NOT NULL,
    contact_name TEXT NOT NULL,
    contact_email TEXT NOT NULL,
    payment_terms_days INTEGER NOT NULL CHECK (payment_terms_days >= 0),
    credit_limit_cents INTEGER NOT NULL CHECK (credit_limit_cents >= 0),
    customer_since TEXT NOT NULL,
    customer_status TEXT NOT NULL,
    UNIQUE (customer_id, contact_email)
) STRICT;

CREATE TABLE invoices (
    invoice_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    invoice_date TEXT NOT NULL,
    due_date TEXT NOT NULL CHECK (due_date >= invoice_date),
    purchase_order_number TEXT NOT NULL,
    invoice_description TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (currency = 'EUR'),
    net_amount_cents INTEGER NOT NULL CHECK (net_amount_cents > 0),
    tax_amount_cents INTEGER NOT NULL CHECK (tax_amount_cents >= 0),
    gross_amount_cents INTEGER NOT NULL CHECK (gross_amount_cents = net_amount_cents + tax_amount_cents),
    UNIQUE (invoice_id, customer_id)
) STRICT;

CREATE TABLE payments (
    payment_id TEXT PRIMARY KEY,
    invoice_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    payment_date TEXT NOT NULL,
    payment_amount_cents INTEGER NOT NULL CHECK (payment_amount_cents > 0),
    currency TEXT NOT NULL CHECK (currency = 'EUR'),
    payment_method TEXT NOT NULL,
    payment_reference TEXT NOT NULL,
    application_date TEXT CHECK (application_date >= payment_date),
    FOREIGN KEY (invoice_id, customer_id) REFERENCES invoices(invoice_id, customer_id)
) STRICT;

CREATE TABLE credit_notes (
    credit_note_id TEXT PRIMARY KEY,
    invoice_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    credit_note_date TEXT NOT NULL,
    credit_note_amount_cents INTEGER NOT NULL CHECK (credit_note_amount_cents > 0),
    currency TEXT NOT NULL CHECK (currency = 'EUR'),
    credit_note_reason TEXT NOT NULL,
    approval_status TEXT NOT NULL CHECK (approval_status IN ('Approved', 'Pending', 'Rejected')),
    approval_date TEXT CHECK (approval_date IS NULL OR (approval_status = 'Approved' AND approval_date >= credit_note_date)),
    FOREIGN KEY (invoice_id, customer_id) REFERENCES invoices(invoice_id, customer_id)
) STRICT;

CREATE TABLE disputes (
    dispute_id TEXT PRIMARY KEY,
    invoice_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    dispute_date TEXT NOT NULL,
    disputed_amount_cents INTEGER NOT NULL CHECK (disputed_amount_cents > 0),
    dispute_category TEXT NOT NULL,
    dispute_description TEXT NOT NULL,
    dispute_status TEXT NOT NULL,
    resolution_date TEXT,
    resolution_notes TEXT,
    CHECK ((dispute_status = 'Open' AND resolution_date IS NULL AND resolution_notes IS NULL)
        OR (dispute_status = 'Resolved' AND resolution_date IS NOT NULL
            AND resolution_date >= dispute_date AND resolution_notes IS NOT NULL)),
    FOREIGN KEY (invoice_id, customer_id) REFERENCES invoices(invoice_id, customer_id)
) STRICT;

CREATE TABLE collection_history (
    activity_id TEXT PRIMARY KEY,
    invoice_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    activity_date TEXT NOT NULL,
    activity_type TEXT NOT NULL,
    communication_channel TEXT NOT NULL,
    activity_status TEXT NOT NULL,
    reminder_level INTEGER NOT NULL CHECK (reminder_level BETWEEN 0 AND 5),
    activity_notes TEXT NOT NULL,
    FOREIGN KEY (invoice_id, customer_id) REFERENCES invoices(invoice_id, customer_id)
) STRICT;

CREATE TABLE customer_emails (
    email_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    invoice_id TEXT NOT NULL,
    received_date TEXT NOT NULL,
    sender_email TEXT NOT NULL,
    email_subject TEXT NOT NULL,
    email_body TEXT NOT NULL,
    expected_response_category TEXT NOT NULL,
    FOREIGN KEY (invoice_id, customer_id) REFERENCES invoices(invoice_id, customer_id),
    FOREIGN KEY (customer_id, sender_email) REFERENCES customers(customer_id, contact_email)
) STRICT;

CREATE TABLE collection_rules (
    rule_id TEXT PRIMARY KEY,
    rule_name TEXT NOT NULL,
    minimum_days_overdue INTEGER NOT NULL,
    maximum_days_overdue INTEGER CHECK (maximum_days_overdue >= minimum_days_overdue),
    action_type TEXT NOT NULL,
    reminder_level INTEGER NOT NULL CHECK (reminder_level BETWEEN 0 AND 5),
    approval_required INTEGER NOT NULL CHECK (approval_required IN (0, 1)),
    exclude_active_disputes INTEGER NOT NULL CHECK (exclude_active_disputes IN (0, 1)),
    minimum_reminder_interval_days INTEGER NOT NULL CHECK (minimum_reminder_interval_days >= 0),
    rule_status TEXT NOT NULL
) STRICT;

CREATE TABLE import_log (
    run_id INTEGER PRIMARY KEY,
    started_utc TEXT NOT NULL,
    finished_utc TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('offline','live')),
    status TEXT NOT NULL CHECK (status IN ('success','failed')),
    stage TEXT NOT NULL,
    row_counts TEXT,
    totals_cents TEXT
) STRICT;

PRAGMA application_id = 1380008241;
PRAGMA user_version = 1;
COMMIT;
