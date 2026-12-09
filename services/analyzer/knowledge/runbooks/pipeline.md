# PIPELINE stage runbook

## Reading the pipeline log
The pipeline log starts with `pipeline started` and `input verified checksum=...`, then `segment processed` and `frames decoded` lines, and ends with `pipeline completed`. A failed pipeline ends with `pipeline failed error_code=...`.

## Unsupported schema version
Signals: `unsupported schema version=X supported=...`; the stage fails with `PIPELINE_SCHEMA_UNSUPPORTED`. Check the `device header` line in the copy log: new vehicle firmware writes the new schema. The pipeline fails, but the change came from the vehicle side. Owner: Data Engineering (add support for the schema), with the Vehicle team informed. Fix: support the new schema version and reprocess.

## Out of memory
Signals: `memory usage high used_mb=... limit_mb=...`, then `worker killed reason=out_of_memory`; the stage fails with `PIPELINE_OOM`. Owner: Data Engineering. Fix: raise the worker memory limit or split the heavy segment, then reprocess.

## Output volume full
Signals: `output volume usage high`, then `write failed errno=ENOSPC path=/output`; the stage fails with `PIPELINE_WRITE_FAILED`. Do not confuse with the station's staging disk: this is the pipeline's storage. Owner: Infrastructure. Fix: extend or clean the output volume, then reprocess.

## Decode errors
Signals: `decode errors segment=... count=...`. Usually a symptom of corrupted input, not a pipeline bug. Compare the checksums of COPY, UPLOAD and the pipeline input: if they differ, the cause is in the upload.

## Timestamp problems
Signals: `timestamp drift sensor=gps` or `segment timestamps before drive start`. The pipeline drops the affected segments. The cause is upstream: the vehicle's GPS time or the station's clock. Check the copy log for `gps time sync lost` or `station clock skew`.
