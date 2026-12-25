-- Invoice documents. The raw remit_* columns are sensitive and are never returned to a model;
-- document_pages.text is redacted and is the only document text a model sees.
CREATE TABLE documents (
    doc_id text PRIMARY KEY,
    payment_id text NOT NULL,
    vendor_id text,
    invoice_no text,
    path text NOT NULL,
    sha256 text NOT NULL,
    page_count int NOT NULL,
    remit_address text,
    remit_bank text,
    remit_phone text
);
CREATE INDEX documents_payment_id_idx ON documents (payment_id);

CREATE TABLE document_pages (
    doc_id text NOT NULL REFERENCES documents (doc_id) ON DELETE CASCADE,
    page int NOT NULL,
    text text NOT NULL,
    PRIMARY KEY (doc_id, page)
);
