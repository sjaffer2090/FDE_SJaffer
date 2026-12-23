-- Attribute-based access control in Unity Catalog for the cold-chain schema.
-- Needs Databricks Runtime 16.4 or later. Review before use: not yet run against a live workspace.

ALTER TABLE coldchain.core.shipments ALTER COLUMN driver_name SET TAGS ('data_class' = 'pii');
ALTER TABLE coldchain.core.carriers ALTER COLUMN contact_email SET TAGS ('data_class' = 'pii');
ALTER TABLE coldchain.core.carriers ALTER COLUMN region SET TAGS ('row_scope' = 'region');

CREATE OR REPLACE FUNCTION coldchain.core.mask_text(val STRING) RETURNS STRING
  RETURN '***';

CREATE OR REPLACE FUNCTION coldchain.core.west_only(region STRING) RETURNS BOOLEAN
  RETURN region = 'west';

-- One policy covers every current and future table in the schema that carries the tag.
CREATE OR REPLACE POLICY mask_pii
ON SCHEMA coldchain.core
COMMENT 'Hide personal data from everyone except operations leads'
COLUMN MASK coldchain.core.mask_text
TO `account users` EXCEPT `coldchain-ops-leads`
FOR TABLES
MATCH COLUMNS has_tag_value('data_class', 'pii') AS pii
ON COLUMN pii;

CREATE OR REPLACE POLICY west_managers
ON SCHEMA coldchain.core
COMMENT 'West managers see west carriers only'
ROW FILTER coldchain.core.west_only
TO `coldchain-west-managers`
FOR TABLES
MATCH COLUMNS has_tag_value('row_scope', 'region') AS region
USING COLUMNS (region);

GRANT USE CATALOG ON CATALOG coldchain TO `coldchain-analysts`;
GRANT USE SCHEMA ON SCHEMA coldchain.core TO `coldchain-analysts`;
GRANT SELECT ON VIEW coldchain.core.shipments_metrics TO `coldchain-analysts`;
GRANT SELECT ON VIEW coldchain.core.readings_metrics TO `coldchain-analysts`;
