-- 002: move the 80% warning threshold from the code into each budget.
-- The budgets table already holds data. NOT NULL with a DEFAULT fills every
-- existing row with 80, so existing budgets behave exactly as before and no
-- row is lost. New budgets can set their own threshold (1-100).
ALTER TABLE budgets ADD warning_percent INT NOT NULL
    CONSTRAINT df_budgets_warning_percent DEFAULT 80
    CONSTRAINT ck_budgets_warning_percent CHECK (warning_percent BETWEEN 1 AND 100);
