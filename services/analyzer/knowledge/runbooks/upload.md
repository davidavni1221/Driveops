# UPLOAD stage runbook

## Reading the upload log
The station reads the vehicle disk and uploads it in one stage. The log starts with `upload started` and a `disk header` line (firmware and schema of the vehicle recorder, number of sessions). Each session (one drive) starts with `session=N started drive_start=... duration_s=...`, then one line per second of driving: `session=N t=HH:MM:SS sensors=7/7 kb=...`. A second with a sensor missing is a WARN line with `missing=<sensor>:<reason>`. The log ends with one `MANIFEST` line per sensor (files and bytes), the `checksum` of what was sent, and `upload completed`. A log without `upload completed` did not finish. `heartbeat`, `throughput` and a few `slow ack` warnings are normal.

## Missing seconds and their reasons
`missing=<sensor>:not_on_disk` means the vehicle never recorded that sensor: the station cannot upload what is not there; see the vehicle runbook. `missing=<sensor>:unreadable` means the data is on the disk but could not be read: a disk problem. The pipeline shows the same seconds as `empty=<sensor>:input_missing`, so the pipeline is not the cause.

## Bad sectors and read retries
Signals: `read retry sector=... attempt=N`, then `unreadable sector ... skipped_bytes=... sensor=...`, then seconds with `missing=<sensor>:unreadable`. The upload still completes, so the requester only notices jumps or freezes in the video. Confirm: the unreadable sector and the missing seconds are the same sensor and time. Owner: Station Support (the disk is failing). Fix: retire the disk; the unreadable seconds are lost.

## Disk removed during the upload
Signals: `usb link reset`, then `device removed` and `read failed errno=ENODEV`; the stage fails with `UPLOAD_DISK_REMOVED`. A driver or a station worker pulled the disk, or the cable is loose. The sessions after that point were not uploaded. Owner: Station Support. Fix: put the disk back or replace the cable, then resume the upload.

## Stalled upload
Signals: the log stops without `upload completed`; the last lines are `request timeout` and `retrying`, ending with `destination not responding`. Long silences between the last lines. Telemetry raises `UPLOAD_NO_PROGRESS`. The station and the disk are fine: the network or the upload gateway is down. Owner: Infrastructure. Fix: restore the station's network or restart the gateway; the upload resumes.

## Slow upload
Signals: `uplink degraded link=lte expected=fiber`, `throughput low mbps=...`. The station's main line is down and the upload runs over the slow backup link. The upload completes and nothing is lost, but the data arrives late. Owner: Infrastructure. Fix: repair the station's main line.

## Resume after a connection reset
Signals: `connection reset by peer`, `reconnecting`, then `resume from offset=X expected_offset=Y` with X different from Y. The upload completes, but the checksum the pipeline received (`input checksum=`) differs from the one the station sent, and the pipeline later reports decode errors. The pipeline is not the cause. Owner: Infrastructure. Fix: delete the cloud copy and upload again from the station.

## Authorization errors
Signals: `request rejected status=403 reason=token_expired`, then `authorization failed`; the stage fails with `UPLOAD_FORBIDDEN`. Owner: Infrastructure. Fix: rotate the upload token and restart the upload.

## Name resolution
Signals: `name resolution failed host=...`, then `cannot resolve upload endpoint`; the stage fails before any second is uploaded. The station's network or DNS settings are wrong. Owner: Infrastructure. Fix: repair DNS on the station network and restart the upload.

## Station machine faults
Signals: `spool disk usage high` then `write failed errno=ENOSPC path=/spool` (the station's own disk is full), or `power supply voltage low` then `station agent restarted reason=power_loss` (the station rebooted). The vehicle disk and the network are fine. Owner: Station Support. Fix: clean the spool disk or repair the power supply, then resume the upload.

## Station clock and timestamps
Signals: `station clock skew seconds=...` in the upload log; later the pipeline may report `upload timestamps before drive start`. The station's time sync is wrong, so file times are shifted. Owner: Station Support. Fix: repair time sync on the station, then reprocess.
