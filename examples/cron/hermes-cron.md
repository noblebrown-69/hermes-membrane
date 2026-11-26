# Run Membrane from a Hermes cron job

If you prefer Hermes's own scheduler to an OS timer, create a cron job whose
prompt is:

> Run membrane_ingest, then membrane_export_digest. Report only the counts and
> any rejected file names with their reasons. Do not retry failed retains.

The tools return JSON and never raise, so an unattended run cannot hang.
