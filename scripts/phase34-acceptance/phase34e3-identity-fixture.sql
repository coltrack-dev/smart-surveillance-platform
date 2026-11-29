-- Synthetic E.3 owner shared by two isolated tenant fixtures; this DB is project-scoped.
BEGIN;
INSERT INTO identity.users (id, issuer, subject, email, email_verified, display_name) VALUES
    ('c3400000-0000-4000-8000-000000000003', 'http://localhost:18181/realms/streaming',
     'd3400000-0000-4000-8000-000000000004', 'e3-owner@example.invalid', TRUE, 'E3 Acceptance Owner');

INSERT INTO identity.tenants (id, slug, display_name, status) VALUES
    ('a3400000-0000-4000-8000-000000000001', 'e3-tenant-a', 'E3 Tenant A', 'ACTIVE'),
    ('b3400000-0000-4000-8000-000000000002', 'e3-tenant-b', 'E3 Tenant B', 'ACTIVE');

INSERT INTO identity.tenant_memberships (tenant_id, user_id, role_code, status) VALUES
    ('a3400000-0000-4000-8000-000000000001', 'c3400000-0000-4000-8000-000000000003', 'OWNER', 'ACTIVE'),
    ('b3400000-0000-4000-8000-000000000002', 'c3400000-0000-4000-8000-000000000003', 'OWNER', 'ACTIVE');
COMMIT;
