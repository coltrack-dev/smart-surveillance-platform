-- The isolated fixture applies Identity migrations directly during fresh DB init.
-- Provide the metadata relation required by V5's privilege revocation statement.
CREATE TABLE identity.flyway_identity_schema_history (id INTEGER);
