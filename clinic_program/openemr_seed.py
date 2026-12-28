"""Writes the OpenEMR demo clinic's SQL (a separate module: running clinic_program.openemr itself would import it twice).

    python -m clinic_program.openemr_seed > seed.sql                          the whole clinic, once, into a fresh OpenEMR
    python -m clinic_program.openemr_seed --appointments > appointments.sql   only the next working day's schedule; run it
                                                                              again before each demo (it clears the notes)
    python -m clinic_program.openemr_seed --today > today.sql                 that schedule plus today's waiting work, booking to
                                                                              billing; run it the morning of a demo"""
import sys

from clinic_program import openemr

if __name__ == "__main__":
    if "--appointments" in sys.argv:
        sys.stdout.write(openemr.appointments_sql())
    elif "--today" in sys.argv:
        sys.stdout.write(openemr.appointments_sql() + openemr.work_sql())
    else:
        sys.stdout.write(openemr.seed_sql() + openemr.appointments_sql())
