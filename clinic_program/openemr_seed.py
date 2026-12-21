"""Writes the OpenEMR demo clinic's seed SQL: python -m clinic_program.openemr_seed > althais-openemr-seed.sql
(a separate module: running clinic_program.openemr itself would import it twice)."""
import sys

from clinic_program import openemr

if __name__ == "__main__":
    sys.stdout.write(openemr.seed_sql())
