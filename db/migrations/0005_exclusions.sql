-- NULL means no diagnostics were collected for this observation.
ALTER TABLE observation.service ADD COLUMN exclusion_counts jsonb
 CHECK (jsonb_typeof(exclusion_counts)='object');
