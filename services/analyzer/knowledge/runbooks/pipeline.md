# PIPELINE stage runbook

## Reading the pipeline log
The pipeline log starts with `pipeline started` and `input checksum=...` (what it received; it must equal the upload's `checksum`). For each session it has one line per second of driving: `session=N t=HH:MM:SS out=7/7 frames=...`, the same seconds as the upload log. A second with a sensor missing is a WARN line with `empty=<sensor>:<reason>`. It ends with `pipeline completed`; a failed pipeline ends with `pipeline failed error_code=...`.

## Empty output: input missing or lost here?
`empty=<sensor>:input_missing` means the pipeline never received those seconds: look at the same seconds in the upload log (facts.cross_check does it). Any other reason (`decode_failed`, `sync_failed`, `bad_timestamp`) means the upload had the data and the pipeline lost it while processing.

## Decoder failures
Signals: `decoder error sensor=... codec=...`, `decoder restart ... skipping_to=next_keyframe`, then seconds with `empty=<sensor>:decode_failed` while the upload log has the same seconds complete. The requester sees the video cut. Owner: Data Engineering. Fix: fix the decoder's error recovery and reprocess the session; the footage comes back because the upload was complete.

## GPS alignment
Signals: `gps alignment failed reason=interpolation_window_exceeded`, then seconds with `empty=gps:sync_failed` while the upload has the GPS. The requester sees a hole in the GPS track. Owner: Data Engineering. Fix: widen the alignment window and reprocess. If the upload log shows `recorder: gps time sync lost`, the cause is the vehicle instead (see the vehicle runbook).

## Unsupported schema version
Signals: `unsupported schema version=X supported=...`; the stage fails with `PIPELINE_SCHEMA_UNSUPPORTED` before the first second. Check the `disk header` line in the upload log: new vehicle firmware writes the new schema. The pipeline fails, but the change came from the vehicle side. Owner: Data Engineering (add support for the schema), with the Vehicle team informed. Fix: support the new schema version and reprocess.

## Out of memory
Signals: `memory usage high used_mb=... limit_mb=...`, then `worker killed reason=out_of_memory`; the stage fails with `PIPELINE_OOM`. Owner: Data Engineering. Fix: raise the worker memory limit or split the heavy segment, then reprocess.

## Output volume full
Signals: `output volume usage high`, then `write failed errno=ENOSPC path=/output`; the stage fails with `PIPELINE_WRITE_FAILED`. Do not confuse with the station's spool disk: this is the pipeline's storage. Owner: Infrastructure. Fix: extend or clean the output volume, then reprocess.

## Decode errors on corrupted input
Signals: `decode errors segment=... count=...` while `input checksum` differs from the upload's `checksum`. A symptom of a corrupted upload, not a pipeline bug: the cause is in the upload.

## Timestamp problems
Signals: `timestamp drift sensor=gps` or `upload timestamps before drive start`. The pipeline drops the affected seconds. The cause is upstream: the vehicle's GPS time or the station's clock. Check the upload log for `gps time sync lost` or `station clock skew`.
