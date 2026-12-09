# UPLOAD stage runbook

## Reading the upload log
The upload log starts with `upload started`, then `chunk ok chunk=N/M` lines, and ends with the uploaded `checksum` and `upload completed`. The uploaded checksum must equal the copy checksum; the pipeline repeats it as `input verified checksum=...`.

## Stalled upload
Signals: the log stops without `upload completed`; the last lines are `request timeout` and `retrying`, ending with `destination not responding`. Long silences between the last lines. Telemetry raises `UPLOAD_NO_PROGRESS`. The station and the disk are fine. Owner: Infrastructure. Fix: check and restart the upload gateway; the upload resumes.

## Resume after a connection reset
Signals: `connection reset by peer`, `reconnecting`, then `resume from offset=X expected_offset=Y` with X different from Y. The upload completes, but the uploaded checksum differs from the copy checksum, and the pipeline later reports decode errors. The pipeline is not the cause. Owner: Infrastructure. Fix: delete the cloud copy and upload again from the station copy.

## Authorization errors
Signals: `request rejected status=403 reason=token_expired`, then `authorization failed`; the stage fails with `UPLOAD_FORBIDDEN`. Owner: Infrastructure. Fix: rotate the upload token and restart the upload.

## Name resolution
Signals: `name resolution failed host=...`, then `cannot resolve upload endpoint`; the stage fails. The station's network or DNS settings are wrong. Owner: Infrastructure. Fix: repair DNS on the station network and restart the upload.
