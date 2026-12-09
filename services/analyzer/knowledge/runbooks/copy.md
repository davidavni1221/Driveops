# COPY stage runbook

## Reading the copy log
The copy log starts with `copy started` and a `device header` line (firmware and schema of the vehicle recorder). It ends with one `MANIFEST` line per sensor (files and bytes), the `checksum` of the copy, and `copy completed`. A copy log without `copy completed` did not finish. Most lines are noise: `chunk ok`, `heartbeat`, `throughput`. A few `temperature high` warnings are normal.

## Bad sectors and read retries
Signals: `read retry sector=... attempt=N` followed by `unreadable sector ... skipped_bytes=...`, often with a `frame gap` warning for the affected sensor. The copy still completes, so the requester only notices jumps or freezes in the video. Confirm: the skipped bytes and the frame gap point to the same sensor and time. Owner: Station Support (the disk is failing). Fix: retire the disk; the skipped data cannot be recovered.

## Device removed during the copy
Signals: `usb link reset`, then `device removed` and `read failed errno=ENODEV`; the stage fails with `COPY_DEVICE_REMOVED`. The copy is partial. Owner: Station Support. Fix: reseat the disk or replace the cable, then restart the copy from the beginning.

## Staging disk full
Signals: `staging disk usage high used_pct=...` rising, then `write failed errno=ENOSPC path=/staging`; the stage fails with `COPY_WRITE_FAILED`. This is the station's own disk, not the vehicle disk. Owner: Station Support. Fix: remove old copies from staging and restart.

## Slow copy
Signals: `usb link speed degraded mode=usb2`, `throughput low`. The copy completes but takes much longer, so the data arrives late. Nothing is lost. Owner: Station Support. Fix: replace the cable or use another port.

## Verification mismatches
Signals: `verify mismatch file=...` near the end of the copy. The station's copy of these files differs from the disk. Check whether the same files fail again on a second copy: if not, suspect the station's storage. Owner: Station Support.

## Station clock and timestamps
Signals: `station clock skew seconds=...` in the copy log; later the pipeline may report `segment timestamps before drive start`. The station's time sync is wrong, so file times are shifted. Owner: Station Support. Fix: repair time sync on the station, then reprocess.
