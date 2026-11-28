# Multi-Tenant Row-Level Security (RLS) & pgvector Indexing

- Enforces strict `tenant_id` partitioning (`TENANT_KSA_01` SAR 15% VAT vs `TENANT_UAE_02` AED 5% VAT).
- Combines PostgreSQL `pgvector` HNSW indexes with `tsvector` GIN full-text indexes.
