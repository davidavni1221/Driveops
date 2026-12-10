# Vehicle and sensors runbook

## Sensor never recorded
Signals: seconds with `missing=<sensor>:not_on_disk` in the upload log, for a whole session or from some point on; if it lasted the whole drive, the `MANIFEST sensor=... files=0 bytes=0` line too. The upload and the pipeline only move what is on the disk, so a sensor that recorded nothing was already empty in the vehicle. Look near the first missing second for recorder warnings about that sensor. Owner: Vehicle. The data cannot be recovered.

## Recorder warnings
Signals: lines starting with `recorder:` in the upload log, such as `rear_cam: device not responding` or `radar: no frames on bus`. The station reads the vehicle recorder's own log, so these are problems that happened during the drive. Owner: Vehicle (camera, radar, cabling, power).

## CAN bus errors
Signals: `recorder: can: bus-off events=...` and `frames dropped`, then seconds with `missing=can:not_on_disk`. Signals such as vehicle speed have holes. Owner: Vehicle (bus termination or harness).

## GPS time sync
Signals: `recorder: gps time sync lost` in the upload log, and `timestamp drift sensor=gps` with `empty=gps:bad_timestamp` in the pipeline. Owner: Vehicle (GPS antenna or receiver).
